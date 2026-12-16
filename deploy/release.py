"""生成、核验和解包 QDjob Linux amd64 离线模拟发行包。仅依赖 Python 标准库。"""

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from pathlib import Path
from zipfile import BadZipFile, ZipFile, ZipInfo, ZIP_STORED

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.2.0"
MANIFEST = "RELEASE.json"
BASE = "deploy/python-image.json"
LOCKS = {"wheels": "requirements-linux.lock", "test-wheels": "requirements-test-linux.lock"}
# 仅允许明确审核过的源码。不要从 Git、目录遍历或 Docker 通配符推导新增文件。
SOURCES = frozenset("""
.env.orchestration.example
Dockerfile.execution
Dockerfile.execution.dockerignore
Dockerfile.manage
Dockerfile.manage.dockerignore
Dockerfile.profiles
Dockerfile.profiles.dockerignore
Dockerfile.reports
Dockerfile.reports.dockerignore
Dockerfile.source
Dockerfile.source.dockerignore
LICENSE
ORCHESTRATION.md
QDjob/__init__.py
qdjob_config_file.py
QDjob/main.py
QDjob/simulation.py
QDjob/task_processor.py
QDjob_editor/app_info.py
QDjob_editor/check_handover.py
QDjob_editor/collect_reports.py
QDjob_editor/core/__init__.py
QDjob_editor/core/profiles.py
QDjob_editor/core/web_config.py
QDjob_editor/execution_service.py
QDjob_editor/manage_profiles.py
QDjob_editor/run_source.py
QDjob_editor/runtime/__init__.py
QDjob_editor/runtime/cron_manager.py
QDjob_editor/runtime/cron_rules.py
QDjob_editor/runtime/execution.py
QDjob_editor/runtime/execution_status.py
QDjob_editor/runtime/handover.py
QDjob_editor/runtime/instance.py
QDjob_editor/runtime/lifecycle.py
QDjob_editor/runtime/local_files.py
QDjob_editor/runtime/run_history.py
QDjob_editor/runtime/run_manager.py
QDjob_editor/runtime/run_reports.py
QDjob_editor/runtime/scheduler.py
QDjob_editor/runtime/service_control.py
QDjob_editor/runtime/simulator.py
QDjob_editor/runtime/tray.py
QDjob_editor/runtime/webui_log.py
QDjob_editor/versions.json
QDjob_editor/web_static/app.js
QDjob_editor/web_static/manage.css
QDjob_editor/web_static/manage.js
QDjob_editor/web_static/reports.css
QDjob_editor/web_static/reports.js
QDjob_editor/web_static/style.css
QDjob_editor/web_templates/login.html
QDjob_editor/web_templates/manage.html
QDjob_editor/web_templates/reports.html
QDjob_editor/webapp/__init__.py
QDjob_editor/webapp/manage_views.py
QDjob_editor/webapp/phone_login.py
QDjob_editor/webapp/report_views.py
QDjob_editor/webapp/web_assets.py
QDjob_editor/webapp/web_auth.py
QDjob_editor/webapp/web_editor.py
QDjob_editor/webui.py
RELEASE.md
compose.execution.yml
compose.manage.yml
compose.observer.yml
compose.orchestration.yml
compose.profiles.yml
compose.reports.yml
compose.source.yml
deploy/build-release.sh
deploy/check-orchestration.sh
deploy/check_orchestration.py
deploy/observer_data.py
deploy/python-image.json
deploy/release-base.sh
deploy/release.py
deploy/source-demo.json
deploy/test-release.sh
pytest.ini
requirements-linux.lock
requirements-manage-phone.txt
requirements-manage.txt
requirements-reports.txt
requirements-test-linux.lock
requirements-tests.txt
tests/fixtures/run_reports.json
tests/test_execution.py
tests/test_execution_service.py
tests/test_handover.py
tests/test_manage_web.py
tests/test_observer_data.py
tests/test_phone_login.py
tests/test_profile_execution.py
tests/test_profiles.py
tests/test_release.py
tests/test_report_web.py
tests/test_run_history.py
tests/test_run_reports.py
tests/test_source.py
""".split())


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_file(root, name):
    path = root / name
    if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError(f"需要独立的普通文件，不能使用链接 {name}")
    return path.read_bytes()


def text(root, name):
    return read_file(root, name).replace(b"\r\n", b"\n")


def materials(root):
    # 只按本地可信发行工具的锁文件解析物料，不能由待解包清单指定路径。
    base = json.loads(text(root, BASE))
    if (not isinstance(base, dict) or base.get("archive") != "python-slim.tar" or base.get("platform") != "linux/amd64"
            or not all(re.fullmatch(r"sha256:[a-f0-9]{64}", str(base.get(field))) for field in ("manifest", "id"))
            or not re.fullmatch(r"[a-f0-9]{64}", str(base.get("sha256")))):
        raise ValueError("基础镜像锁文件无效")
    hashes = {base["archive"]: base["sha256"]}
    for directory, lock in LOCKS.items():
        for line in text(root, lock).decode().splitlines():
            if not line or line.startswith("#"):
                continue
            match = re.fullmatch(r"([a-z0-9_]+)==([0-9.]+) --hash=sha256:([0-9a-f]{64})  # ([\w.\-]+\.whl)", line)
            if not match or not match[4].startswith(f"{match[1]}-{match[2]}-"):
                raise ValueError(f"依赖锁格式无效 {lock}")
            key = directory + "/" + match[4]
            if key in hashes:
                raise ValueError("依赖锁存在重复文件")
            hashes[key] = match[3]
    return base, hashes


def audit_contexts(data):
    for name in sorted(SOURCES):
        if not name.endswith(".dockerignore"):
            continue
        rules = data[name].decode().splitlines()
        allowed = {"!" + path for path in SOURCES if path.startswith(("QDjob/", "QDjob_editor/", "requirements-"))}
        if name in ("Dockerfile.execution-real.dockerignore", "Dockerfile.real-admin.dockerignore"):
            allowed.add("!qdjob_config_file.py")
        allowed.add("!deploy/source-demo.json")
        if name in ("Dockerfile.reports.dockerignore", "Dockerfile.manage.dockerignore"):
            allowed.add("!wheels/*.whl")
        if rules[:1] != ["**"] or not set(rules[1:]) <= allowed:
            raise ValueError(f"构建上下文超出发行白名单 {name}")


def inventory(data, policy=ROOT):
    base, locked = materials(policy)
    if data.keys() != SOURCES | locked.keys():
        raise ValueError("发行文件缺失或出现白名单外文件")
    for name in (BASE, *LOCKS.values()):
        if data[name] != text(policy, name):
            raise ValueError(f"与本地物料锁不一致 {name}")
    audit_contexts(data)
    files = {}
    for name, content in sorted(data.items()):
        digest = sha(content)
        if name in locked and digest != locked[name]:
            raise ValueError(f"物料指纹不一致 {name}")
        files[name] = {"size": len(content), "sha256": digest}
    manifest = {"format": 1, "product": "qdjob-orchestration", "version": VERSION,
                "base": base, "packages": {d: sorted(n.split("/")[1] for n in locked if n.startswith(d + "/"))
                                           for d in LOCKS}, "files": files}
    return (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode()


def collect(root, cache):
    _, locked = materials(root)
    data = {name: text(root, name) for name in SOURCES}
    for directory in LOCKS:
        folder = cache / directory
        if folder.resolve() != folder or {directory + "/" + p.name for p in folder.iterdir()} != {
                name for name in locked if name.startswith(directory + "/")}:
            raise ValueError(f"离线安装包目录与锁文件不一致 {directory}")
    data.update((name, read_file(cache, name)) for name in locked)
    data[MANIFEST] = inventory(data, root)
    return data


def pack(root, cache, output):
    data = collect(root, cache)
    # ZIP 固定条目顺序、权限和时间，采用无压缩存储，避免依赖本机压缩库版本。
    with ZipFile(output, "x") as archive:
        for name, content in sorted(data.items()):
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | 0o600) << 16
            archive.writestr(entry, content)
    return data[MANIFEST]


def check_directory(root):
    _, locked = materials(root)
    files = SOURCES | locked.keys() | {MANIFEST}
    allowed = {root / name for name in files}
    allowed.update(root / parent for name in files for parent in Path(name).parents)
    if any(p.is_symlink() or p not in allowed for p in root.rglob("*")):
        raise ValueError("请在无额外文件、目录和链接的全新发行目录下执行")
    data = {name: read_file(root, name) for name in files}
    if data.pop(MANIFEST) != inventory(data, root):
        raise ValueError("解包内容与发行清单不一致")
    return json.loads(data[BASE])["id"]


def _verified_contents(archive, expected, policy):
    _, locked = materials(policy)
    files = SOURCES | locked.keys() | {MANIFEST}
    if archive.resolve() != Path(os.path.abspath(archive)) or not archive.is_file():
        raise ValueError("发行包必须是普通文件，不能使用符号链接")
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if expected and digest != expected:
            raise ValueError("发行包整体指纹不一致")
        stream.seek(0)
        with ZipFile(stream) as bundle:
            if len(bundle.infolist()) != len(files) or set(bundle.namelist()) != files:
                raise ValueError("发行包中存在重复、缺失或未许可路径")
            data = {}
            for member in bundle.infolist():
                if (member.orig_filename != member.filename or member.compress_type != ZIP_STORED
                        or not stat.S_ISREG(member.external_attr >> 16) or member.flag_bits
                        or member.file_size > (48 << 20 if member.filename == "python-slim.tar" else 4 << 20)):
                    raise ValueError("发行包条目类型或大小异常")
                data[member.filename] = bundle.read(member)
    manifest = data.pop(MANIFEST)
    if manifest != inventory(data, policy):
        raise ValueError("发行包内容与清单不一致")
    data[MANIFEST] = manifest
    return digest, data


def compare(archive, expected, root):
    """只读比对同一版发行白名单。物料按本地锁核验，源码按打包时的换行规则对照。"""
    if not expected or not re.fullmatch("[0-9a-f]{64}", expected):
        raise ValueError("请提供完整的 SHA-256 指纹")
    digest, data = _verified_contents(archive, expected, root)
    changed = [name for name in sorted(SOURCES) if text(root, name) != data[name]]
    return {"version": VERSION, "sha256": digest, "checked": len(SOURCES), "changed": changed}


def verify(archive, *, expected=None, output=None, policy=ROOT):
    digest, data = _verified_contents(archive, expected, policy)
    if output is not None:
        output = Path(output)
        if output.resolve() != Path(os.path.abspath(output)):
            raise ValueError("目标路径不能包含符号链接")
        if output.exists():
            raise FileExistsError(output)
        staging = Path(tempfile.mkdtemp(prefix=f".{output.name}.tmp-", dir=output.parent))
        try:
            for name, content in data.items():
                path = staging / name
                path.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
                with path.open("xb") as target:
                    target.write(content)
            os.rename(staging, output)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
    return digest


def stream_base():
    """去掉归档的公共标签，避免导入时改写服务器已有的 python:3.13-slim。"""
    import io
    import tarfile

    base, _ = materials(ROOT)
    raw = read_file(ROOT, base["archive"])
    if sha(raw) != base["sha256"]:
        raise ValueError("离线基础镜像归档指纹不一致")
    with tarfile.open(fileobj=io.BytesIO(raw)) as src, tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as dst:
        for item in src:
            content = src.extractfile(item)
            if item.name == "manifest.json":
                image, = json.load(content)
                image["RepoTags"] = []
                payload = json.dumps([image]).encode()
                item.size = len(payload)
                content = io.BytesIO(payload)
            dst.addfile(item, content)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    build = commands.add_parser("pack", help="从白名单源码和离线物料生成新包")
    build.add_argument("--materials", type=Path, required=True)
    build.add_argument("--output", type=Path, required=True)
    for name, help_text in (
        ("verify", "校验发行包"), ("unpack", "核对指纹并恢复到全新目录"),
        ("compare", "只读比对发行包与当前源码，存在差异时返回 3"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("archive", type=Path)
        command.add_argument("--sha256", required=name != "verify")
        if name == "unpack":
            command.add_argument("--output", type=Path, required=True)
    commands.add_parser("check", help="核对当前发行目录，输出锁定的基础镜像 ID")
    commands.add_parser("base-stream", help="将去除标签的已校验基础镜像写到标准输出")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.action == "check":
            print(check_directory(ROOT))
        elif args.action == "base-stream":
            stream_base()
        elif args.action == "pack":
            pack(ROOT, args.materials.absolute(), args.output)
            print(verify(args.output), args.output.name)
        elif args.action == "compare":
            result = compare(args.archive, args.sha256, ROOT)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 3 if result["changed"] else 0
        else:
            if args.sha256 is not None and not re.fullmatch("[0-9a-f]{64}", args.sha256):
                raise ValueError("请提供完整的 SHA-256 指纹")
            print(verify(args.archive, expected=args.sha256, output=getattr(args, "output", None)), args.archive.name)
    except (OSError, ValueError, BadZipFile, KeyError) as exc:
        print(f"发行校验失败，{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
