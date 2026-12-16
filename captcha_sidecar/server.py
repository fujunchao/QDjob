"""QDjob 验证码 sidecar —— 伪装 janiquiz.dpdns.org 的两个端点。

QDjob(Captcha.py) 的付费点：
  POST /gettxcollect  (files: icon, bg, tdc_js ; data: tokenid, user_agent)
      -> {data:{collect, eks, positions:[[x,y]...]}}
  POST /gettxpower    (data: tokenid, prefix, md5)
      -> {data:{pow_answer, pow_calc_time}}

本服务把这两步全部本地化：
  positions  <- OpenCV 检测 + 视觉模型配对
  collect/eks<- 本地 Node.js(jsdom) 跑官方 TDC.js
  pow_answer <- 本地 md5 暴力（带 300~500ms 的假 calc_time）
"""

from __future__ import annotations

import argparse
import email
import email.policy
import json
import logging
import os
import pathlib
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from pairing import solve_positions, solve_slider  # noqa: E402

from crack_tcaptcha.pow import solve_pow  # noqa: E402
from crack_tcaptcha.trajectory import (  # noqa: E402
    generate_click_trajectory,
    generate_slide_trajectory,
    merge_trajectories,
)

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("shim")

try:
    import crack_tcaptcha as _ct
    _pkg_js = pathlib.Path(_ct.__file__).parent / "tdc" / "js"
except Exception:  # pragma: no cover
    _pkg_js = pathlib.Path(__file__).parent / "js"

JS_DIR = pathlib.Path(os.environ.get("TCAP_JS_DIR", str(_pkg_js)))
NODE = os.environ.get("TCAP_NODE", "/usr/bin/node")
TDC_SANDBOX = os.environ.get("TCAP_TDC_SANDBOX", "/usr/local/bin/tdc_sandbox")
MAX_TDC_TIMEOUT = 30.0
MAX_TDC_SOURCE = 4 * 1024 * 1024
MAX_TDC_OUTPUT = 1024 * 1024
MAX_REQUEST_BODY_HARD_LIMIT = 12 * 1024 * 1024
MAX_HTTP_WORKERS = 4


def parse_tdc_timeout(value):
    """验证 TDC 超时，避免 env 将单请求占用时间放大到任意值。"""
    try:
        timeout = float(value)
    except (TypeError, ValueError):
        timeout = 20.0
    return min(MAX_TDC_TIMEOUT, max(1.0, timeout))


TDC_TIMEOUT = parse_tdc_timeout(os.environ.get("TCAP_TDC_TIMEOUT", "20"))
try:
    MAX_REQUEST_BODY = min(
        MAX_REQUEST_BODY_HARD_LIMIT,
        max(64 * 1024, int(os.environ.get("TCAP_MAX_REQUEST_BODY", str(MAX_REQUEST_BODY_HARD_LIMIT)))),
    )
except ValueError:
    MAX_REQUEST_BODY = MAX_REQUEST_BODY_HARD_LIMIT
SETTINGS_FILE = os.environ.get("TCAP_SETTINGS_FILE", "/qdjob-data/config.json")
DEFAULT_UA = ("Mozilla/5.0 (Linux; Android 13; PDEM10 Build/TP1A.220905.001; wv) "
              "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/109.0.5414.86 "
              "MQQBrowser/6.2 TBS/047601 Mobile Safari/537.36 QDJSSDK/1.0  QDNightStyle_1  "
              "QDReaderAndroid/7.9.384/1466/1000032/OPPO/QDShowNativeLoading")


class RequestBodyError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def read_request_body(headers, stream, limit=MAX_REQUEST_BODY):
    """严格读取有长度上限的请求体，不接受 chunked 传输。"""
    if headers.get("Transfer-Encoding"):
        raise RequestBodyError(501, "Transfer-Encoding is unsupported")
    raw_length = headers.get("Content-Length")
    if raw_length is None:
        raise RequestBodyError(411, "Content-Length is required")
    try:
        length = int(raw_length)
    except (TypeError, ValueError):
        raise RequestBodyError(400, "invalid Content-Length") from None
    if length < 0:
        raise RequestBodyError(400, "invalid Content-Length")
    if length > limit:
        raise RequestBodyError(413, "request body too large")
    body = stream.read(length) if length else b""
    if len(body) != length:
        raise RequestBodyError(400, "incomplete request body")
    return body

def load_vision_settings():
    """Read captcha_service from QDjob config.json; environment variables are fallback."""
    env_base = os.environ.get("TCAP_VISION_BASE", "").strip().rstrip("/")
    env_model = os.environ.get("TCAP_VISION_MODEL", "").strip()
    env_key = os.environ.get("TCAP_VISION_KEY", "")
    try:
        env_timeout = float(os.environ.get("TCAP_VISION_TIMEOUT", "150"))
    except ValueError:
        env_timeout = 150.0
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as fh:
            cfg = json.load(fh)
        service = cfg.get("captcha_service") if isinstance(cfg, dict) else None
        if isinstance(service, dict):
            base = str(service.get("vision_base") or "").strip().rstrip("/") or env_base
            model = str(service.get("vision_model") or "").strip() or env_model
            key = str(service.get("vision_key") or "") or env_key
            raw_timeout = service.get("vision_timeout")
            try:
                timeout = float(raw_timeout) if raw_timeout not in (None, "") else env_timeout
            except (TypeError, ValueError):
                timeout = env_timeout
            return {"base": base, "model": model, "key": key, "timeout": timeout}
    except (OSError, ValueError, TypeError):
        pass
    return {"base": env_base, "model": env_model, "key": env_key, "timeout": env_timeout}

def parse_multipart(body: bytes, content_type: str):
    """返回 (fields: dict[str,str], files: dict[str, bytes])"""
    msg = email.message_from_bytes(
        b"Content-Type: " + content_type.encode() + b"\r\nMIME-Version: 1.0\r\n\r\n" + body,
        policy=email.policy.default,
    )
    fields, files = {}, {}
    if not msg.is_multipart():
        return fields, files
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        payload = part.get_payload(decode=True) or b""
        fname = part.get_filename()
        if fname:
            files[name] = payload
        else:
            fields[name] = payload.decode("utf-8", "replace")
    return fields, files


def run_tdc(tdc_source: str | bytes, clicks: list, ua: str, kind: str = "click") -> dict:
    """kind='click' 走多点点击轨迹；kind='slider' 走单段滑动轨迹（clicks=[(init_x,init_y),(tx,ty)]）。"""
    if isinstance(tdc_source, bytes):
        tdc_source = tdc_source.decode("utf-8", "strict")
    if not isinstance(tdc_source, str) or len(tdc_source.encode("utf-8")) > MAX_TDC_SOURCE:
        raise ValueError("TDC source is invalid or too large")
    if kind == "slider":
        (ix, iy), (tx, ty) = clicks[0], clicks[1]
        traj = generate_slide_trajectory(ix, iy, tx, ty)
    else:
        segs, px, py = [], 0, 0
        for cx, cy in clicks:
            segs.append(generate_click_trajectory(px, py, cx, cy))
            px, py = cx, cy
        traj = merge_trajectories(segs).model_copy(update={"kind": "click"})
    payload = {
        "tdc_source": tdc_source,
        "ua": ua,
        "trajectory": {
            "kind": traj.kind,
            "points": [{"x": p.x, "y": p.y, "t": p.t} for p in traj.points],
            "total_ms": traj.total_ms,
        },
        "debug": os.environ.get("TCAP_TDC_DEBUG") == "1",
    }
    child_env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "NODE_PATH": "/usr/lib/node_modules",
        "HOME": "/nonexistent",
        "TMPDIR": "/tmp",
    }
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        proc = subprocess.Popen(
            [TDC_SANDBOX, NODE, str(JS_DIR / "tdc_executor_local.js")],
            stdin=subprocess.PIPE,
            stdout=stdout,
            stderr=stderr,
            cwd=str(JS_DIR),
            env=child_env,
            start_new_session=True,
        )
        try:
            proc.communicate(
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                timeout=TDC_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise TimeoutError("TDC execution timed out") from None
        stdout.seek(0)
        stderr.seek(0)
        output = stdout.read(MAX_TDC_OUTPUT + 1)
        errors = stderr.read(MAX_TDC_OUTPUT + 1)
    if len(output) > MAX_TDC_OUTPUT or len(errors) > MAX_TDC_OUTPUT:
        raise RuntimeError("tdc executor output exceeded limit")
    if proc.returncode != 0:
        raise RuntimeError(f"tdc executor exit {proc.returncode}: {errors.decode(errors='replace')[-400:]}")
    return json.loads(output.decode("utf-8"))


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 10

    def log_message(self, fmt, *args):
        log.info("%s - %s", self.address_string(), fmt % args)

    def _send(self, code: int, obj: dict):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/healthz"):
            self._send(200, {"ok": True, "ts": int(time.time())})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        try:
            body = read_request_body(self.headers, self.rfile)
        except RequestBodyError as exc:
            self.close_connection = True
            self._send(exc.status, {"code": 1, "message": str(exc)})
            return
        except (OSError, TimeoutError):
            self.close_connection = True
            self._send(408, {"code": 1, "message": "request body read timed out"})
            return
        ctype = self.headers.get("Content-Type", "")
        path = self.path.split("?")[0].rstrip("/")

        if path.endswith("/gettxpower"):
            return self._handle_power(body, ctype)
        if path.endswith("/gettxcollectslider"):
            return self._handle_collect_slider(body, ctype)
        if path.endswith("/gettxcollect"):
            return self._handle_collect(body, ctype)
        self._send(404, {"error": f"unknown endpoint {path}"})

    # -------------------------------------------------- /gettxcollectslider
    def _handle_collect_slider(self, body: bytes, ctype: str):
        t0 = time.time()
        try:
            fields, files = parse_multipart(body, ctype)
            bg = files.get("bg")
            tdc_js = files.get("tdc_js")
            ua = fields.get("user_agent") or DEFAULT_UA
            raw_init = fields.get("init_pos") or ""
            if not (bg and tdc_js):
                return self._send(400, {"code": 1,
                                        "message": f"缺少文件 (bg={bool(bg)}, tdc_js={bool(tdc_js)})"})
            try:
                init_pos = json.loads(raw_init) if isinstance(raw_init, str) else raw_init
                init_x, init_y = int(init_pos[0]), int(init_pos[1])
            except Exception:
                return self._send(400, {"code": 1, "message": f"init_pos 解析失败: {raw_init!r}"})

            tx, ty, info = solve_slider(bg, (init_x, init_y))
            log.info("slider ok: %s", json.dumps(info, ensure_ascii=False))

            tdc = run_tdc(tdc_js, [(init_x, init_y), (tx, ty)], ua, kind="slider")

            log.info("slider tdc ok collect=%d eks=%d",
                     len(tdc.get("collect", "")), len(tdc.get("eks", "")))
            return self._send(200, {"code": 0, "data": {
                "collect": tdc.get("collect", ""),
                "eks": tdc.get("eks", ""),
                "positions": [tx, ty],
                "processing_time": round(time.time() - t0, 3),
                "remaining_calls": -1,
            }})
        except Exception as e:
            log.exception("slider collect failed")
            return self._send(500, {"code": 1, "message": f"{type(e).__name__}: {e}"})

    # -------------------------------------------------- /gettxpower
    def _handle_power(self, body: bytes, ctype: str):
        from urllib.parse import parse_qs
        fields = {k: v[0] for k, v in parse_qs(body.decode("utf-8", "replace")).items()}
        prefix = fields.get("prefix", "")
        md5 = fields.get("md5", "")
        if not prefix or not md5:
            return self._send(400, {"code": 1, "message": "prefix/md5 missing"})
        try:
            t0 = time.time()
            answer, calc_ms = solve_pow(prefix, md5, min_ms=300, max_ms=500)
            log.info("pow ok nonce=%s calc=%dms took=%.2fs", answer[len(prefix):], calc_ms, time.time() - t0)
            return self._send(200, {"code": 0, "data": {
                "pow_answer": answer,
                "pow_calc_time": calc_ms,
                "processing_time": round(time.time() - t0, 3),
                "remaining_calls": -1,
            }})
        except Exception as e:
            log.exception("pow failed")
            return self._send(500, {"code": 1, "message": str(e)})

    # -------------------------------------------------- /gettxcollect
    def _handle_collect(self, body: bytes, ctype: str):
        t0 = time.time()
        try:
            fields, files = parse_multipart(body, ctype)
            bg = files.get("bg")
            icon = files.get("icon")
            tdc_js = files.get("tdc_js")
            ua = fields.get("user_agent") or DEFAULT_UA
            if not (bg and icon and tdc_js):
                return self._send(400, {
                    "code": 1,
                    "message": f"缺少文件 (bg={bool(bg)}, icon={bool(icon)}, tdc_js={bool(tdc_js)})",
                })

            positions, info = solve_positions(bg, icon, vision=load_vision_settings())
            log.info("pairing ok: %s", json.dumps(info, ensure_ascii=False))

            tdc = run_tdc(tdc_js, [tuple(p) for p in positions], ua)

            log.info("tdc ok collect=%d eks=%d", len(tdc.get("collect", "")), len(tdc.get("eks", "")))
            return self._send(200, {"code": 0, "data": {
                "collect": tdc.get("collect", ""),
                "eks": tdc.get("eks", ""),
                "positions": positions,
                "processing_time": round(time.time() - t0, 3),
                "remaining_calls": -1,
            }})
        except Exception as e:
            log.exception("collect failed")
            return self._send(500, {"code": 1, "message": f"{type(e).__name__}: {e}"})


class BoundedThreadingHTTPServer(ThreadingHTTPServer):
    """对同时处理的连接设上限，避免慢请求无限创建线程。"""

    daemon_threads = True
    request_queue_size = 16

    def __init__(self, server_address, handler, max_workers=MAX_HTTP_WORKERS):
        self._worker_slots = threading.BoundedSemaphore(max_workers)
        super().__init__(server_address, handler)

    def process_request(self, request, client_address):
        if not self._worker_slots.acquire(blocking=False):
            try:
                request.sendall(
                    b"HTTP/1.1 503 Service Unavailable\r\n"
                    b"Connection: close\r\nContent-Length: 0\r\n\r\n"
                )
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._worker_slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._worker_slots.release()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=443)
    ap.add_argument("--cert", required=True)
    ap.add_argument("--key", required=True)
    args = ap.parse_args()

    srv = BoundedThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(args.cert, args.key)
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    log.info("shim listening on 127.0.0.1:%d (TLS), js_dir=%s", args.port, JS_DIR)
    srv.serve_forever()


if __name__ == "__main__":
    main()
