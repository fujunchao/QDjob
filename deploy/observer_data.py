"""备份和恢复报告、模拟执行与独立档案数据。只读访问已停服的源目录。"""

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
from contextlib import ExitStack, closing, contextmanager
from itertools import zip_longest
from pathlib import Path

REPORT_DB = "history/reports.sqlite3"
EXECUTION_DB = "state/.qdjob-execution.sqlite3"
REPORT_FILES = {REPORT_DB, "state/.webui_auth.json", "state/.webui_secret_key"}
EXECUTION_FILES = {EXECUTION_DB, "mock-plan/crontab.txt"}
OPTIONAL_FILES = {"state/logs/manual_run.log", "mock-plan/.qdjob_schedule_disabled"}
MANAGER_FILES = {".manage_auth.json", ".manage-state"}
TABLES = {"profiles.json", "versions.json"}
MANIFEST = "manifest.json"
ROTATION = re.compile(r"executor/state/logs/manual_run\.log\.(?:[0-9]+|[0-9]{4}-[0-9]{2}-[0-9]{2})")


def layout(version):
    if version == 1:
        return "report-data", "execution-data"
    if version == 2:
        return "report", "executor"
    raise ValueError("不支持的备份格式")


def allowed_files(version, names):
    report, executor = layout(version)
    required = {f"{report}/{name}" for name in REPORT_FILES} | {f"{executor}/{name}" for name in EXECUTION_FILES}
    optional = {f"{executor}/{name}" for name in OPTIONAL_FILES}
    if version == 2:
        required.update(f"manager/{name}" for name in MANAGER_FILES)
        optional.update(f"manager/{name}" for name in TABLES)
        optional.update(name for name in names if ROTATION.fullmatch(name))
    return required, optional


def connect(path):
    return closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_batches(reports, executor):
    # 仅在独立模拟栈配对。启动失败没有子进程，也不会有批次头和报告。
    runs = reports.execute("SELECT id, report FROM runs ORDER BY id")
    closed = executor.execute("SELECT id, exit_code FROM executions WHERE state='closed' ORDER BY id")
    for run, batch in zip_longest(runs, closed):
        if not run or not batch or run[0] != batch[0]:
            raise ValueError("模拟执行与报告批次不匹配，请核对采集结果")
        info = json.loads(run[1])
        if (not isinstance(info, dict) or info.get("id") != batch[0] or info.get("simulation") is not True
                or not info.get("finished_at") or type(info.get("exit_code")) is not int or info["exit_code"] != batch[1]):
            raise ValueError("模拟报告缺少结束记录、模拟标记或退出码不一致")


def check_databases(report, execution, *, match_batches=False):
    with connect(source_file(report, REPORT_DB)) as reports, connect(source_file(execution, EXECUTION_DB)) as executor:
        for conn in (reports, executor):
            if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("数据库完整性检查失败")
        reports.execute("SELECT updated, warning FROM ingestion WHERE id=1")
        reports.execute("SELECT id, status FROM notices LIMIT 1")
        if match_batches:
            check_batches(reports, executor)
        return {
            "reports": reports.execute("SELECT count(*) FROM runs").fetchone()[0],
            "executions": executor.execute("SELECT count(*) FROM executions").fetchone()[0],
        }


def check_paused(execution):
    if os.path.lexists(execution / "state/.qdjob_run.json"):
        raise ValueError("模拟执行器仍有运行标记")
    with connect(source_file(execution, EXECUTION_DB)) as db:
        row = db.execute("SELECT revision, expression FROM handover WHERE slot=1").fetchone()
        unresolved = db.execute("SELECT 1 FROM executions WHERE state IS NULL OR state NOT IN ('closed','start_error') "
                                "OR (state='closed' AND exit_code IS NULL) LIMIT 1").fetchone()
        if not row or row[0] is not None or not isinstance(row[1], str) or unresolved:
            raise ValueError("请先暂停模拟执行器并确认在途批次结果")
        return row[1]


def source_file(root, name):
    path = root / name
    if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("缺少必需的普通文件或路径包含符号链接")
    return path


def check_login(reports):
    auth = json.loads(source_file(reports, "state/.webui_auth.json").read_text(encoding="utf8"))
    key = source_file(reports, "state/.webui_secret_key").read_text(encoding="utf8").strip()
    if not isinstance(auth, dict) or not isinstance(auth.get("hash"), str) or not auth["hash"] or not key:
        raise ValueError("报告端登录设置不完整")


def check_manager(manager, execution, expression):
    # 旧版报告备份仍可单文件运行。新版复用发行目录中的档案、计划校验规则。
    editor = str(Path(__file__).resolve().parents[1] / "QDjob_editor")
    if editor not in sys.path:
        sys.path.insert(0, editor)
    from core.profiles import ProfileStore, unique_object
    from runtime.handover import inspect_source

    auth = json.loads(source_file(manager, ".manage_auth.json").read_bytes(), object_pairs_hook=unique_object)
    if (not isinstance(auth, dict) or set(auth) != {"hash"} or not isinstance(auth["hash"], str)
            or not auth["hash"] or source_file(manager, ".manage-state").stat().st_size):
        raise ValueError("管理端口令设置或目录标记无效")
    for name in TABLES:
        if os.path.lexists(manager / name):
            source_file(manager, name)
    if set(inspect_source(execution / "mock-plan", expression)["issues"]) - {"legacy_enabled"}:
        raise ValueError("模拟计划与执行记录不一致或计划目录仍有运行标记")
    return ProfileStore(manager).check_simulation_backup()


@contextmanager
def stopped(root):
    """与管理写入、常驻服务及监督进程互斥，不创建或更新源文件。"""
    import fcntl

    with ExitStack() as stack:
        for name in ("manager/.profiles.lock", "executor/state/.qdjob-service.lock", "executor/state/.qdjob-execution.lock"):
            if os.path.lexists(root / name):
                stream = stack.enter_context(source_file(root, name).open("rb"))
                try:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise ValueError("请停止模拟项目全部服务后再备份") from None
        yield


def new_directory(output, *sources):
    if output.resolve() != Path(os.path.abspath(output)) or any(output.resolve().is_relative_to(source) for source in sources):
        raise ValueError("目标必须独立于源目录")
    output.mkdir(mode=0o700)
    return output.resolve()


def copy_file(source, target, *, database=False):
    target.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    if database:
        with connect(source) as src, closing(sqlite3.connect(target)) as dst:
            src.backup(dst)
    else:
        shutil.copyfile(source, target)
    target.chmod(0o600)


def check_data(root, version):
    report, executor = layout(version)
    check_login(root / report)
    expression = check_paused(root / executor)
    counts = check_databases(root / report, root / executor, match_batches=version == 2)
    if version == 2:
        counts.update(check_manager(root / "manager", root / executor, expression))
    return counts


def verify(backup):
    manifest = json.loads(source_file(backup, MANIFEST).read_text(encoding="utf8"))
    if not isinstance(manifest, dict) or type(manifest.get("version")) is not int:
        raise ValueError("不支持的备份格式")
    files = manifest.get("files")
    if not isinstance(files, dict):
        raise ValueError("备份文件清单无效")
    required, optional = allowed_files(manifest["version"], files)
    if not required <= files.keys() <= required | optional:
        raise ValueError("备份文件清单无效")
    expected_paths = {backup / name for name in files.keys() | {MANIFEST}}
    expected_paths.update(backup / parent for name in files for parent in Path(name).parents)
    if any(p.is_symlink() or p not in expected_paths for p in backup.rglob("*")):
        raise ValueError("备份目录含清单外文件或链接")
    for name, expected in files.items():
        if digest(source_file(backup, name)) != expected:
            raise ValueError("备份指纹不一致")
    if check_data(backup, manifest["version"]) != manifest.get("counts"):
        raise ValueError("备份批次数不一致")
    return manifest


def make_backup(reports, execution, output, *, orchestration=None):
    version = 2 if orchestration else 1
    report, executor = layout(version)
    sources = {report: reports, executor: execution}
    logs = []
    if orchestration:
        sources["manager"] = orchestration / "manager"
        check_data(orchestration, version)
        directory = execution / "state/logs"
        if directory.resolve() != directory:
            raise ValueError("模拟日志目录不能经过链接")
        logs = [p.relative_to(orchestration).as_posix() for p in directory.glob("manual_run.log.*")]
        output = new_directory(output, orchestration)
    else:
        check_login(reports)
        check_paused(execution)
        output = new_directory(output, reports, execution)
    required, optional = allowed_files(version, logs)
    files = {}
    for name in sorted(required | optional):
        group, relative = name.split("/", 1)
        root = sources[group]
        if name in optional and not os.path.lexists(root / relative):
            continue
        source = source_file(root, relative)
        copy_file(source, output / name, database=relative in (REPORT_DB, EXECUTION_DB))
        files[name] = digest(output / name)
    check_paused(execution)
    manifest = {"version": version, "files": files, "counts": check_data(output, version)}
    (output / MANIFEST).write_text(json.dumps(manifest, indent=2), encoding="utf8")
    return verify(output)


def restore(backup, output):
    manifest = verify(backup)
    output = new_directory(output, backup)
    for name, expected in manifest["files"].items():
        copy_file(source_file(backup, name), output / name)
        if digest(output / name) != expected:
            raise ValueError("恢复后文件指纹不一致")
    version = manifest["version"]
    if check_data(output, version) != manifest["counts"]:
        raise ValueError("恢复后批次数不一致")
    (output / "status").mkdir(mode=0o700)
    (output / layout(version)[1] / "state/logs").mkdir(mode=0o700, exist_ok=True)
    if version == 2:
        (output / "switches").mkdir(mode=0o700)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    save = commands.add_parser("backup", help="从已暂停的模拟执行器和报告目录生成备份")
    save.add_argument("--reports", type=Path, required=True)
    save.add_argument("--execution", type=Path, required=True)
    stack = commands.add_parser("backup-stack", help="备份已停服的独立模拟项目，包括管理设置")
    stack.add_argument("--data", type=Path, required=True)
    load = commands.add_parser("restore", help="校验并恢复到新目录")
    for command in (load, commands.add_parser("verify", help="校验备份文件和数据库")):
        command.add_argument("backup", type=Path)
    for command in (save, stack, load):
        command.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        for key in ("reports", "execution", "data", "backup"):
            path = getattr(args, key, None)
            if path is not None and path.resolve() != Path(os.path.abspath(path)):
                raise ValueError("源目录不能经过符号链接")
        if args.action == "backup-stack":
            root = args.data.resolve()
            with stopped(root):
                result = make_backup(root / "report", root / "executor", args.output, orchestration=root)
        elif args.action == "backup":
            result = make_backup(args.reports.resolve(), args.execution.resolve(), args.output)
        elif args.action == "restore":
            result = restore(args.backup.resolve(), args.output)
        else:
            result = verify(args.backup.resolve())
    except (OSError, ValueError, sqlite3.Error) as exc:
        if type(exc) is ValueError:
            print(str(exc), file=sys.stderr)
        else:
            print(f"操作失败，请核对源文件、目标目录和服务状态。错误类型为 {type(exc).__name__}", file=sys.stderr)
        return 1
    print(json.dumps(result["counts"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
