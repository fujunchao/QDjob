"""执行器与报告网页之间的单向状态快照，不包含控制指令、日志和批次编号。"""

import json
import re
import tempfile
import time
from pathlib import Path

FILENAME = "execution.json"
MAX_AGE = 30
MAX_SNAPSHOT = 1024
MAX_VERSION = 80
_RUNNER_FIELDS = ("kind", "version", "artifact_sha256")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


def _runner_view(runner):
    """校验并复制二开真实执行器的公开标识，拒绝缺失、多余或格式不符的字段。"""
    if not isinstance(runner, dict) or set(runner) != set(_RUNNER_FIELDS):
        raise ValueError("runner 标识字段无效")
    version = runner["version"]
    if type(version) is not str or not 1 <= len(version) <= MAX_VERSION:
        raise ValueError("runner 版本格式无效")
    if any(ord(char) < 32 or ord(char) == 127 for char in version):
        raise ValueError("runner 版本格式无效")
    if runner["kind"] != "candidate":
        raise ValueError("runner 类型无效")
    digest = runner["artifact_sha256"]
    if type(digest) is not str or _SHA256.fullmatch(digest) is None:
        raise ValueError("runner 源码摘要无效")
    return {field: runner[field] for field in _RUNNER_FIELDS}


def publish_status(directory, mode, state, execution, runner=None):
    snapshot = {
        "observed": time.time(),
        "mode": mode,
        "state": state,
        "batch": execution["state"],
        "exit_code": execution.get("exit_code"),
    }
    # 旧调用不传 runner 时不写该字段；只有明确给出二开真实执行器标识才附加。
    if runner is not None:
        snapshot["runner"] = _runner_view(runner)
    raw = json.dumps(snapshot).encode()
    if len(raw) > MAX_SNAPSHOT:
        raise ValueError
    # 在同一挂载目录内原子替换，网页始终只能读到一份完整的快照。
    stream = tempfile.NamedTemporaryFile(dir=directory, delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(raw)
        temp.replace(directory / FILENAME)
    finally:
        temp.unlink(missing_ok=True)


def read_status(directory, *, include_observed=False):
    """读取并校验状态快照；默认不返回观测时间（报告端/旧调用方只拿公共字段）。

    真实执行器管理端需要展示"N 秒前"，可显式传 include_observed=True；
    观测时间本身不是私有字段，private 字段仍一律不返回。
    """
    if not directory:
        return {"availability": "disabled"}
    try:
        path = Path(directory) / FILENAME
        if path.is_symlink() or not path.is_file():
            raise ValueError
        with path.open("rb") as stream:
            raw = stream.read(1025)
        if len(raw) > MAX_SNAPSHOT:
            raise ValueError
        data = json.loads(raw)
        observed, mode, state = data["observed"], data["mode"], data["state"]
        batch, code = data["batch"], data["exit_code"]
        # runner 可选：旧快照没有该字段；存在但内容非法时整份快照立即视为不可用。
        runner = _runner_view(data["runner"]) if "runner" in data else None
        now = time.time()
        if type(observed) not in (float, int) or not 0 < observed <= now:
            raise ValueError
        if now - observed >= MAX_AGE:
            return {"availability": "stale"}
        if mode not in ("simulation", "executable") or state not in ("active", "paused", "draining"):
            raise ValueError
        if batch not in ("idle", "running", "closed", "unknown", "start_error"):
            raise ValueError
        if batch == "unknown" and state == "active":
            raise ValueError
        if batch == "closed":
            if type(code) is not int or not -(2**31) <= code <= 2**31 - 1:
                raise ValueError
        elif code is not None:
            raise ValueError
        result = {
            "availability": "fresh", "mode": mode, "state": state, "batch": batch, "exit_code": code,
        }
        if include_observed:
            result["observed"] = observed
        if runner is not None:
            result["runner"] = runner
        return result
    except (OSError, ValueError, KeyError, TypeError):
        return {"availability": "unavailable"}
