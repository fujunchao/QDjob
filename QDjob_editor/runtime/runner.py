"""二开真实执行器的启动契约、源码摘要校验与受控环境。"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import stat
import sys
from dataclasses import dataclass
from pathlib import Path

KIND = "candidate"
MAX_MANIFEST = 64 * 1024
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
# 只把运行所需的宿主环境传给真实子进程；其余变量必须由 manifest 显式给出。
INHERITED_ENV = (
    "PATH", "HOME", "TMPDIR", "TZ", "LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
    "QDJOB_TCAP_BASE", "QDJOB_CONNECT_TIMEOUT", "QDJOB_READ_TIMEOUT",
    "PYTHONUNBUFFERED", "PYTHONIOENCODING", "PYTHONDONTWRITEBYTECODE",
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
    "http_proxy", "https_proxy", "all_proxy", "no_proxy",
)


@dataclass(frozen=True)
class RunnerSpec:
    """由构建期 manifest 固定下来的真实运行器。"""

    kind: str
    argv: tuple[str, ...]
    cwd: Path
    env: dict[str, str]
    version: str
    artifact_root: Path
    artifact_sha256: str
    log: Path

    def public(self) -> dict[str, str]:
        """只暴露可展示、无路径的版本证据。"""
        return {
            "kind": self.kind,
            "version": self.version,
            "artifact_sha256": self.artifact_sha256,
        }


def tree_digest(root: Path) -> str:
    """对源码树逐文件按相对路径和内容做稳定摘要；不接受链接或特殊文件。"""
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("执行器源码目录无效")
    root = root.resolve()
    digest = hashlib.sha256()
    entries = sorted(root.rglob("*"))
    for path in entries:
        rel = path.relative_to(root)
        if path.is_symlink():
            raise ValueError("执行器源码目录不能包含符号链接")
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError("执行器源码目录只能包含普通文件")
        name = rel.as_posix().encode("utf-8")
        digest.update(len(name).to_bytes(4, "big"))
        digest.update(name)
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1 << 20), b""):
                digest.update(chunk)
    return digest.hexdigest()


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("manifest 存在重复字段")
        result[key] = value
    return result


def _validate_spec(data) -> RunnerSpec:
    if not isinstance(data, dict):
        raise ValueError("manifest 必须是 JSON 对象")
    allowed = {"kind", "argv", "cwd", "env", "version", "artifact_root", "artifact_sha256", "log"}
    unknown = set(data) - allowed
    required = allowed - {"env", "log"}
    if unknown:
        raise ValueError("manifest 含未知字段")
    if not required.issubset(data):
        raise ValueError("manifest 缺少必需字段")
    if data["kind"] != KIND:
        raise ValueError("只接受二开真实执行器")
    version = data["version"]
    if not isinstance(version, str) or not 1 <= len(version) <= 80 or any(ord(ch) < 32 or ord(ch) == 127 for ch in version):
        raise ValueError("执行器版本格式无效")
    argv = data["argv"]
    if not isinstance(argv, list) or not 1 <= len(argv) <= 32:
        raise ValueError("执行器启动参数必须是非空数组")
    if not all(isinstance(item, str) and item and len(item) <= 4096 and "\x00" not in item for item in argv):
        raise ValueError("执行器启动参数格式无效")
    if any(item.startswith("--simulate") for item in argv):
        raise ValueError("真实执行器不允许模拟参数")
    executable = Path(argv[0])
    # 官方 Python 镜像的 /usr/local/bin/python 是符号链接，解释器本身由固定镜像提供；
    # 这里只约束入口是绝对路径、解析后可执行，源码完整性仍由 artifact 摘要约束。
    if not executable.is_absolute() or not executable.is_file() or not os.access(executable, os.X_OK):
        raise ValueError("执行器入口必须是可执行文件的绝对路径")
    raw_cwd = Path(data["cwd"])
    if not raw_cwd.is_absolute() or not raw_cwd.is_dir() or raw_cwd.is_symlink():
        raise ValueError("执行器工作目录必须是已存在的绝对路径")
    cwd = raw_cwd.resolve()
    if not os.access(cwd, os.W_OK | os.X_OK):
        raise ValueError("执行器工作目录不可写")
    root = Path(data["artifact_root"])
    if not root.is_absolute():
        raise ValueError("源码摘要目录必须是绝对路径")
    if root.is_symlink() or not root.is_dir():
        raise ValueError("源码摘要目录无效")
    root = root.resolve()
    if cwd == root or cwd.is_relative_to(root) or root.is_relative_to(cwd):
        raise ValueError("执行器工作目录不能与源码目录重叠")
    supplied = data["artifact_sha256"]
    if not isinstance(supplied, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", supplied):
        raise ValueError("源码摘要格式无效")
    supplied = supplied.lower()
    actual = tree_digest(root)
    if not hmac.compare_digest(supplied, actual):
        raise ValueError("执行器源码摘要不匹配，拒绝启动")
    raw_env = data.get("env", {})
    if not isinstance(raw_env, dict) or len(raw_env) > 64:
        raise ValueError("执行器环境格式无效")
    env = {}
    for key, value in raw_env.items():
        if not isinstance(key, str) or not _ENV_NAME.fullmatch(key):
            raise ValueError("执行器环境变量名无效")
        if not isinstance(value, str) or "\x00" in value or len(value) > 4096:
            raise ValueError("执行器环境变量值无效")
        env[key] = value
    log = Path(data.get("log") or (cwd / "logs" / "manual_run.log"))
    if not log.is_absolute() or log.exists() and (log.is_symlink() or not log.is_file()):
        raise ValueError("执行日志路径无效")
    log = log.resolve()
    if log == root or log.is_relative_to(root) or log.is_dir():
        raise ValueError("执行日志不能写入源码目录")
    return RunnerSpec(KIND, tuple(argv), cwd, env, version, root, actual, log)


def load_runner(manifest: str | os.PathLike[str]) -> RunnerSpec:
    """读取并校验构建期 runner manifest；摘要不符即失败，绝不回退模拟。"""
    path = Path(manifest)
    if not path.is_absolute():
        raise ValueError("runner manifest 必须使用绝对路径")
    try:
        info = path.lstat()
    except OSError as exc:
        raise ValueError("runner manifest 不存在") from exc
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_MANIFEST:
        raise ValueError("runner manifest 必须是普通文件且不超过 64 KiB")
    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("runner manifest 无法解析") from exc
    return _validate_spec(data)


def _overlap(left: Path, right: Path) -> bool:
    return left == right or left.is_relative_to(right) or right.is_relative_to(left)


def validate_layout(spec: RunnerSpec, workdir, status_dir=None) -> None:
    """真实任务目录不能与控制库、状态快照或源码树混放。"""
    state = Path(workdir).resolve()
    for label, path in (("真实工作目录", spec.cwd), ("源码目录", spec.artifact_root)):
        if _overlap(state, path):
            raise ValueError(f"候选状态目录不能与{label}重叠")
    if spec.log.is_relative_to(state):
        raise ValueError("执行日志必须写入真实运行目录，不能写入候选状态目录")
    if status_dir is not None:
        status = Path(status_dir).resolve()
        if _overlap(status, spec.cwd) or _overlap(status, spec.log):
            raise ValueError("状态快照目录必须独立于真实运行目录和执行日志")
        if _overlap(status, state):
            raise ValueError("状态快照目录必须独立于候选状态目录")


def child_environment(spec: RunnerSpec, inherited: dict[str, str] | None = None) -> dict[str, str]:
    """仅继承基础运行变量，并叠加 manifest 中明确给出的配置。"""
    inherited = os.environ if inherited is None else inherited
    env = {name: inherited[name] for name in INHERITED_ENV if name in inherited}
    # 批次日志统一按 UTF-8 写入；manifest 显式值仍可覆盖。
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env.update(spec.env)
    return env


def make_manifest(args) -> dict:
    raw_argv = json.loads(args.argv)
    env = {}
    for pair in args.env:
        if "=" not in pair:
            raise ValueError("--env 需要使用 NAME=VALUE")
        key, value = pair.split("=", 1)
        if key in env:
            raise ValueError("--env 变量重复")
        env[key] = value
    data = {
        "kind": KIND,
        "argv": raw_argv,
        "cwd": args.cwd,
        "env": env,
        "version": args.version,
        "artifact_root": args.artifact_root,
        "artifact_sha256": tree_digest(Path(args.artifact_root)),
    }
    if args.log:
        data["log"] = args.log
    spec = _validate_spec(data)
    return {**data, "artifact_sha256": spec.artifact_sha256}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="二开真实执行器 manifest")
    commands = parser.add_subparsers(dest="action", required=True)
    manifest = commands.add_parser("manifest", help="生成并校验 runner manifest")
    manifest.add_argument("--artifact-root", required=True)
    manifest.add_argument("--cwd", required=True)
    manifest.add_argument("--version", required=True)
    manifest.add_argument("--argv", required=True, help="JSON 字符串数组")
    manifest.add_argument("--env", action="append", default=[], metavar="NAME=VALUE")
    manifest.add_argument("--log")
    manifest.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    try:
        data = make_manifest(args)
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.chmod(output, 0o644)
    except (ValueError, TypeError, OSError, json.JSONDecodeError) as exc:
        print("runner manifest 生成失败：", exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
