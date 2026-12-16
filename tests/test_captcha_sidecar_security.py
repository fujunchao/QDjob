"""验证码 sidecar 的请求与动态脚本隔离边界。"""

from __future__ import annotations

import email
import io
import json
import os
import socket
import sys
import threading
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def sidecar(monkeypatch, tmp_path):
    """用最小假的 crack-tcaptcha 模块导入 HTTP 服务，不访问外网。"""
    package = types.ModuleType("crack_tcaptcha")
    package.__file__ = str(tmp_path / "crack_tcaptcha" / "__init__.py")
    package.__path__ = []
    pow_module = types.ModuleType("crack_tcaptcha.pow")
    pow_module.solve_pow = lambda *args, **kwargs: ("answer", 300)
    trajectory_module = types.ModuleType("crack_tcaptcha.trajectory")
    trajectory_module.generate_click_trajectory = lambda *args, **kwargs: None
    trajectory_module.generate_slide_trajectory = lambda *args, **kwargs: None
    trajectory_module.merge_trajectories = lambda *args, **kwargs: None
    monkeypatch.setitem(sys.modules, "crack_tcaptcha", package)
    monkeypatch.setitem(sys.modules, "crack_tcaptcha.pow", pow_module)
    monkeypatch.setitem(sys.modules, "crack_tcaptcha.trajectory", trajectory_module)
    monkeypatch.syspath_prepend(str(ROOT / "captcha_sidecar"))
    sys.modules.pop("captcha_sidecar.server", None)
    module = __import__("captcha_sidecar.server", fromlist=["server"])
    yield module
    sys.modules.pop("captcha_sidecar.server", None)


def test_runner_uses_sandbox_and_does_not_inherit_secrets(sidecar, monkeypatch):
    calls = []
    processes = []
    point = types.SimpleNamespace(x=10, y=20, t=1)

    class Trajectory:
        kind = "click"
        points = [point]
        total_ms = 1

        def model_copy(self, update):
            self.kind = update["kind"]
            return self

    monkeypatch.setenv("TCAP_VISION_KEY", "vision-secret")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "host-secret")
    monkeypatch.setenv("PATH", "/safe/bin")
    monkeypatch.setattr(sidecar, "TDC_SANDBOX", "/usr/local/bin/tdc_sandbox")
    monkeypatch.setattr(sidecar, "NODE", "/usr/bin/node")
    monkeypatch.setattr(sidecar, "generate_click_trajectory", lambda *args, **kwargs: Trajectory())
    monkeypatch.setattr(sidecar, "merge_trajectories", lambda *args, **kwargs: Trajectory())
    def fake_popen(*args, **kwargs):
        calls.append((args, kwargs))

        class Process:
            returncode = 0

            def communicate(self, input, timeout):
                self.input = input
                self.timeout = timeout
                kwargs["stdout"].write(b'{"collect":"c","eks":"e"}')
                kwargs["stderr"].write(b"")

        process = Process()
        processes.append(process)
        return process

    monkeypatch.setattr(sidecar.subprocess, "Popen", fake_popen)

    result = sidecar.run_tdc("x" * 200, [(10, 20)], "test-agent")

    args, kwargs = calls[0]
    assert args[0] == ["/usr/local/bin/tdc_sandbox", "/usr/bin/node", str(sidecar.JS_DIR / "tdc_executor_local.js")]
    child_env = kwargs["env"]
    assert child_env == {"PATH": "/usr/local/bin:/usr/bin:/bin", "NODE_PATH": "/usr/lib/node_modules", "HOME": "/nonexistent", "TMPDIR": "/tmp"}
    assert "TCAP_VISION_KEY" not in child_env
    assert "AWS_SECRET_ACCESS_KEY" not in child_env
    payload = json.loads(processes[0].input)
    assert payload["tdc_source"] == "x" * 200
    assert "tdc_js_path" not in payload
    assert kwargs["start_new_session"] is True
    assert calls[0][1]["env"] == child_env
    assert result == {"collect": "c", "eks": "e"}


def test_runner_timeout_is_bounded_even_if_environment_is_large(sidecar, monkeypatch):
    point = types.SimpleNamespace(x=1, y=2, t=1)

    class Trajectory:
        kind = "click"
        points = [point]
        total_ms = 1

        def model_copy(self, update):
            self.kind = update["kind"]
            return self

    monkeypatch.setenv("TCAP_TDC_TIMEOUT", "99999")
    sidecar.TDC_TIMEOUT = sidecar.parse_tdc_timeout("99999")
    monkeypatch.setattr(sidecar, "TDC_SANDBOX", "sandbox")
    monkeypatch.setattr(sidecar, "generate_click_trajectory", lambda *args, **kwargs: Trajectory())
    monkeypatch.setattr(sidecar, "merge_trajectories", lambda *args, **kwargs: Trajectory())
    def fake_popen(*args, **kwargs):
        class Process:
            returncode = 0

            def communicate(self, input, timeout):
                assert timeout <= sidecar.MAX_TDC_TIMEOUT
                kwargs["stdout"].write(b"{}")
                kwargs["stderr"].write(b"")

        return Process()

    monkeypatch.setattr(sidecar.subprocess, "Popen", fake_popen)

    sidecar.run_tdc("x" * 200, [(1, 2)], "ua")

    assert sidecar.TDC_TIMEOUT == sidecar.MAX_TDC_TIMEOUT


def test_runner_kills_sandbox_when_wall_clock_deadline_expires(sidecar, monkeypatch):
    point = types.SimpleNamespace(x=1, y=2, t=1)

    class Trajectory:
        kind = "click"
        points = [point]
        total_ms = 1

        def model_copy(self, update):
            return self

    class Process:
        returncode = -9
        killed = False
        calls = 0

        def communicate(self, *args, **kwargs):
            self.calls += 1
            if self.calls == 1:
                raise sidecar.subprocess.TimeoutExpired("tdc_sandbox", sidecar.TDC_TIMEOUT)

        def kill(self):
            self.killed = True

    process = Process()
    monkeypatch.setattr(sidecar, "generate_click_trajectory", lambda *args, **kwargs: Trajectory())
    monkeypatch.setattr(sidecar, "merge_trajectories", lambda *args, **kwargs: Trajectory())
    monkeypatch.setattr(sidecar.subprocess, "Popen", lambda *args, **kwargs: process)

    with pytest.raises(TimeoutError, match="timed out"):
        sidecar.run_tdc("x" * 200, [(1, 2)], "ua")
    assert process.killed is True
    assert process.calls == 2


def test_request_body_rejects_missing_negative_and_oversize_lengths(sidecar):
    with pytest.raises(sidecar.RequestBodyError) as missing:
        sidecar.read_request_body({}, io.BytesIO(b""))
    assert missing.value.status == 411

    with pytest.raises(sidecar.RequestBodyError) as invalid:
        sidecar.read_request_body({"Content-Length": "-1"}, io.BytesIO(b""))
    assert invalid.value.status == 400

    with pytest.raises(sidecar.RequestBodyError) as too_large:
        sidecar.read_request_body({"Content-Length": str(sidecar.MAX_REQUEST_BODY + 1)}, io.BytesIO(b""))
    assert too_large.value.status == 413


def test_request_body_rejects_chunked_transfer_and_short_reads(sidecar):
    with pytest.raises(sidecar.RequestBodyError) as chunked:
        sidecar.read_request_body({"Transfer-Encoding": "chunked"}, io.BytesIO(b""))
    assert chunked.value.status == 501

    with pytest.raises(sidecar.RequestBodyError) as short:
        sidecar.read_request_body({"Content-Length": "5"}, io.BytesIO(b"abc"))
    assert short.value.status == 400


def test_bounded_server_rejects_connections_when_worker_slots_are_full(sidecar, monkeypatch):
    server = sidecar.BoundedThreadingHTTPServer(("127.0.0.1", 0), sidecar.Handler, max_workers=1)
    request, peer = socket.socketpair()
    monkeypatch.setattr(server, "shutdown_request", lambda sock: None)
    try:
        assert server._worker_slots.acquire(blocking=False)
        server.process_request(request, peer)
        response = peer.recv(1024)
        assert b"503 Service Unavailable" in response
    finally:
        server._worker_slots.release()
        request.close()
        peer.close()
        server.server_close()


def test_docker_contract_contains_nonroot_tdc_boundary_and_limits():
    compose = (ROOT / "compose.execution-real.yml").read_text(encoding="utf-8")
    dockerfile = (ROOT / "captcha_sidecar" / "Dockerfile").read_text(encoding="utf-8")
    launcher = (ROOT / "captcha_sidecar" / "tdc_sandbox.c").read_text(encoding="utf-8")

    assert "read_only: true" in compose
    assert "pids_limit:" in compose
    assert "no-new-privileges:true" in compose
    assert "cap_drop: [ALL]" in compose
    assert "TCAP_MAX_REQUEST_BODY" in compose
    assert "tdc_sandbox.c" in dockerfile
    assert "landlock" in launcher.lower()
    assert "SECCOMP_RET_ERRNO" in launcher
    assert "__NR_socket" in launcher
    assert "setuid" in launcher
    assert "DENY_SYSCALL(__NR_execve)" in launcher
    assert "LD_PRELOAD" in launcher
