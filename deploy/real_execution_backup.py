"""6B 二开真实执行器的离线备份、校验与恢复工具。

本工具独立于 deploy/observer_data.py（后者只允许 simulation=True 的模拟数据），
不导入 QDjob_editor，也不把来源目录的真实内容或绝对路径写到标准输出；终端只回显计数摘要。

用法：
    python deploy/real_execution_backup.py backup --runtime DIR --state DIR --reports SQLITE --output NEWDIR
    python deploy/real_execution_backup.py verify --snapshot DIR
    python deploy/real_execution_backup.py restore --snapshot DIR --output NEWDIR

快照布局（恢复目录保持同一布局，因此恢复目录本身也可以再次 verify）：
    manifest.json
    runtime/...          来源 runtime 的全部普通文件（保留相对路径）
    state/...            来源 state 的安全文件；SQLite 数据库经 backup API 生成单文件快照
    reports/<name>       来源 reports 单个 SQLite 文件的一致性快照

安全约束：
    * 输出目录必须不存在；先在同级父目录的私有临时目录中构建，成功后再原子改名。
    * 不跟随符号链接/Windows 重解析点，不接收特殊文件；POSIX 下目录 0700、文件 0600。
    * 来源 state 必须处于可备份状态：handover.revision 为空、无 running/未知/结果未确认
      的执行记录、无 .qdjob_run.json 运行标记；从未启动、没有执行库的新 state 允许。
    * state 中的锁文件与 SQLite 的 -wal/-shm/-journal 旁路文件不进入快照。

边界：备份全过程持有执行监督共享锁，阻止候选任务启动或激活。原版调度及其他外部写入者不受此锁约束，仍需人工暂停并确认。快照会复核候选状态；清单无签名，无法防止有意篡改。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import sys
import tempfile
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

FORMAT = "qdjob-real-execution-backup"
VERSION = 1
MANIFEST = "manifest.json"
CATEGORIES = ("runtime", "state", "reports")
EXECUTION_DB = ".qdjob-execution.sqlite3"
RUN_MARKER = ".qdjob_run.json"
LOCK_SUFFIX = ".lock"
SQLITE_SUFFIX = ".sqlite3"
SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")
TERMINAL_STATES = ("closed", "start_error")
MAX_MANIFEST_BYTES = 32 * 1024 * 1024
MAX_ENTRIES = 100000
CHUNK = 1 << 20
COUNT_KEYS = (
    "runtime_files",
    "state_files",
    "reports_files",
    "copied_files",
    "sqlite_databases",
    "directories",
    "total_bytes",
)
MANIFEST_KEYS = {"format", "version", "created_at", "files", "directories", "counts"}
FILE_KEYS = {"path", "size", "sha256", "storage"}
RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}


class BackupError(ValueError):
    """可预期的校验或状态失败；消息不包含真实数据内容和来源绝对路径。"""


# ---------------------------------------------------------------------------
# 基础路径与文件安全工具
# ---------------------------------------------------------------------------


def _absolute(path):
    """把用户传入的路径规范成绝对路径（不跟随最后一级链接）。"""
    return Path(os.path.abspath(os.fspath(path)))


def _lexists(path):
    return os.path.lexists(os.fspath(path))


def _is_reparse(info):
    flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return bool(flag and (getattr(info, "st_file_attributes", 0) & flag))


def _kind(path):
    """按 lstat 判断路径：missing/dir/file；链接、重解析点、特殊文件直接拒绝。"""
    try:
        info = os.lstat(os.fspath(path))
    except FileNotFoundError:
        return "missing"
    except OSError:
        raise BackupError("无法访问路径") from None
    if stat.S_ISLNK(info.st_mode) or _is_reparse(info):
        raise BackupError("路径包含符号链接或重解析点，拒绝处理")
    if stat.S_ISDIR(info.st_mode):
        return "dir"
    if stat.S_ISREG(info.st_mode):
        return "file"
    raise BackupError("路径是特殊文件，拒绝处理")


def _entry_kind(entry):
    """按 lstat 判断目录项类型；符号链接、重解析点、特殊文件一律拒绝。"""
    try:
        info = entry.stat(follow_symlinks=False)
    except OSError:
        raise BackupError("无法读取目录项属性") from None
    if entry.is_symlink() or _is_reparse(info):
        raise BackupError("来源或快照中包含符号链接或重解析点，拒绝处理")
    if stat.S_ISDIR(info.st_mode):
        return "dir"
    if stat.S_ISREG(info.st_mode):
        return "file"
    raise BackupError("来源或快照中包含特殊文件，拒绝处理")


def _open_regular(path):
    """以不跟随链接的方式打开只读普通文件并返回二进制流。"""
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(os.fspath(path), flags)
    except OSError:
        raise BackupError("无法打开普通文件") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise BackupError("只接受普通文件")
    except BaseException:
        os.close(fd)
        raise
    return os.fdopen(fd, "rb")


def _chmod(path, mode):
    try:
        os.chmod(os.fspath(path), mode)
    except OSError:
        if os.name == "posix":
            raise BackupError("无法收紧输出文件权限") from None


def _new_private_dir(path):
    """创建 0700 新目录；已存在（包括链接）时拒绝。"""
    try:
        os.mkdir(os.fspath(path), 0o700)
    except OSError:
        raise BackupError("无法创建输出目录") from None
    _chmod(path, 0o700)


def _create_private_file(target):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(os.fspath(target), flags, 0o600)
    except OSError:
        raise BackupError("无法创建输出文件") from None
    return os.fdopen(fd, "wb")


def _copy_file(source, target):
    """复制普通文件并返回 (字节数, SHA-256)；目标以 0600 独占创建。"""
    digest = hashlib.sha256()
    size = 0
    try:
        with _open_regular(source) as src:
            with _create_private_file(target) as dst:
                while True:
                    chunk = src.read(CHUNK)
                    if not chunk:
                        break
                    dst.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
    except BackupError:
        raise
    except OSError:
        raise BackupError("复制文件失败") from None
    _chmod(target, 0o600)
    return size, digest.hexdigest()


def _measure_regular(path):
    """流式计算普通文件 (字节数, SHA-256)。"""
    digest = hashlib.sha256()
    size = 0
    try:
        with _open_regular(path) as stream:
            while True:
                chunk = stream.read(CHUNK)
                if not chunk:
                    break
                digest.update(chunk)
                size += len(chunk)
    except BackupError:
        raise
    except OSError:
        raise BackupError("读取文件失败") from None
    return size, digest.hexdigest()


def _remove_tree(path):
    """尽力清理本次创建的临时目录；绝不触碰调用方已有目录。"""
    try:
        shutil.rmtree(path, ignore_errors=True)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# SQLite 一致性快照
# ---------------------------------------------------------------------------


def _readonly_uri(path):
    return Path(os.path.abspath(os.fspath(path))).as_uri() + "?mode=ro"


def _is_sqlite_sidecar(name):
    lowered = name.lower()
    for suffix in SIDECAR_SUFFIXES:
        if lowered.endswith(suffix) and lowered[: -len(suffix)].endswith(SQLITE_SUFFIX):
            return True
    return False


def _check_sqlite_sidecars(path):
    """打开来源数据库前，确认旁路文件不是链接/目录/特殊文件。"""
    for suffix in SIDECAR_SUFFIXES:
        side = Path(os.fspath(path) + suffix)
        if _lexists(side) and _kind(side) != "file":
            raise BackupError("SQLite 旁路文件不是普通文件，拒绝读取")


def _sqlite_backup(source, target):
    """用 SQLite backup API 生成自包含单文件快照；来源以只读方式打开，不修改。"""
    if _kind(source) != "file":
        raise BackupError("SQLite 来源必须是普通文件")
    _check_sqlite_sidecars(source)
    try:
        fd = os.open(
            os.fspath(target),
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
            0o600,
        )
        os.close(fd)
    except OSError:
        raise BackupError("无法创建数据库快照文件") from None
    _chmod(target, 0o600)
    try:
        with closing(sqlite3.connect(_readonly_uri(source), uri=True, timeout=5)) as src:
            if src.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise BackupError("来源 SQLite 数据库完整性检查失败")
            dst = sqlite3.connect(os.fspath(target), timeout=5)
            try:
                src.backup(dst)
                # backup 会保留来源的 WAL 标记；转为 DELETE 才能得到不依赖 -wal/-shm 的单文件快照。
                mode = dst.execute("PRAGMA journal_mode=DELETE").fetchone()
                if not mode or str(mode[0]).lower() != "delete":
                    raise BackupError("无法生成单文件 SQLite 快照")
            finally:
                dst.close()
    except BackupError:
        raise
    except sqlite3.Error:
        raise BackupError("SQLite 数据库不可读或已损坏") from None
    _chmod(target, 0o600)
    for suffix in SIDECAR_SUFFIXES:
        if _lexists(Path(os.fspath(target) + suffix)):
            raise BackupError("SQLite 快照仍依赖旁路文件，已拒绝")
    return _measure_regular(target)


def _sqlite_integrity(path):
    """只读打开快照中的 SQLite 文件并做完整性检查。"""
    try:
        with closing(sqlite3.connect(_readonly_uri(path), uri=True, timeout=5)) as conn:
            rows = conn.execute("PRAGMA integrity_check").fetchall()
    except sqlite3.Error:
        raise BackupError("快照中的 SQLite 数据库不可读或已损坏") from None
    if rows != [("ok",)]:
        raise BackupError("快照中的 SQLite 数据库完整性检查失败")


# ---------------------------------------------------------------------------
# 清单路径规则
# ---------------------------------------------------------------------------


def _validate_snapshot_path(path):
    """校验并拆分快照内相对路径（POSIX 风格），拒绝越界、保留名与控制字符。"""
    if not isinstance(path, str) or not 1 <= len(path) <= 4096:
        raise BackupError("清单路径无效")
    if "\\" in path or ":" in path or "\x00" in path:
        raise BackupError("清单路径无效")
    parts = path.split("/")
    if not 2 <= len(parts) <= 64 or parts[0] not in CATEGORIES:
        raise BackupError("清单路径无效")
    for part in parts:
        if part in ("", ".", "..") or part.endswith(".") or part.endswith(" "):
            raise BackupError("清单路径无效")
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in part):
            raise BackupError("清单路径无效")
        if part.split(".", 1)[0].upper() in RESERVED_NAMES:
            raise BackupError("清单路径包含系统保留设备名")
    return parts


def _state_file_skipped(name):
    """state 内不进入快照的文件名：锁文件与 SQLite 旁路文件（不区分大小写）。"""
    lower = name.lower()
    return lower.endswith(LOCK_SUFFIX) or _is_sqlite_sidecar(name)


def _state_file_allowed(parts):
    """清单里的 state 条目必须不是运行标记、锁文件或 SQLite 旁路文件。"""
    name = parts[-1]
    if len(parts) == 2 and name.lower() == RUN_MARKER.lower():
        return False
    return not _state_file_skipped(name)


def _entry_for(path, size, sha256, storage):
    return {"path": path, "size": size, "sha256": sha256, "storage": storage}


def _compute_counts(files, directories):
    counts = {key: 0 for key in COUNT_KEYS}
    for item in files:
        category = item["path"].split("/", 1)[0]
        counts[category + "_files"] += 1
        if item["storage"] == "sqlite-backup":
            counts["sqlite_databases"] += 1
        else:
            counts["copied_files"] += 1
        counts["total_bytes"] += item["size"]
    counts["directories"] = len(directories)
    return counts


# ---------------------------------------------------------------------------
# 来源状态检查（只读取执行库的交接/批次状态，不读取业务内容）
# ---------------------------------------------------------------------------


def _table_exists(conn, name):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


@contextmanager
def _execution_lock(state):
    """Acquire the execution supervisor's shared non-blocking lock."""
    path = Path(state) / ".qdjob-execution.lock"
    if _lexists(path) and _kind(path) != "file":
        raise BackupError("执行锁必须是普通文件")
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags, 0o600)
    except OSError:
        raise BackupError("无法打开执行锁") from None
    stream = os.fdopen(descriptor, "a+b")
    acquired = False
    try:
        if os.name == "nt":
            import msvcrt

            stream.seek(0, os.SEEK_END)
            if stream.tell() == 0:
                stream.write(b"\0")
                stream.flush()
            stream.seek(0)
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                yield False
                return
        else:
            import fcntl

            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except (BlockingIOError, PermissionError):
                yield False
                return
        acquired = True
        yield True
    finally:
        try:
            if acquired:
                if os.name == "nt":
                    import msvcrt

                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        finally:
            stream.close()


def inspect_state(state):
    """确认候选 state 可备份；只核对运行标记、交接 revision 与批次状态。"""
    state = _absolute(state)
    if _kind(state) != "dir":
        raise BackupError("state 必须是真实目录（不接受链接或特殊文件）")
    if _lexists(state / RUN_MARKER):
        raise BackupError("存在运行标记 .qdjob_run.json，请先暂停执行器并确认无在途批次")
    db = state / EXECUTION_DB
    if not _lexists(db):
        # 从未启动过的新 state 允许没有执行库；但只剩旁路文件时状态无法确认。
        for suffix in SIDECAR_SUFFIXES:
            if _lexists(Path(os.fspath(db) + suffix)):
                raise BackupError("执行库缺失但存在残留旁路文件，无法确认候选状态")
        return {"has_db": False}
    if _kind(db) != "file":
        raise BackupError("执行库路径不是普通文件")
    _check_sqlite_sidecars(db)
    try:
        with closing(sqlite3.connect(_readonly_uri(db), uri=True, timeout=5)) as conn:
            if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise BackupError("执行库完整性检查失败，无法确认候选状态")
            if _table_exists(conn, "handover"):
                row = conn.execute(
                    "SELECT revision FROM handover WHERE slot=1"
                ).fetchone()
                if row is not None and row[0] not in (None, ""):
                    raise BackupError(
                        "交接 revision 非空（候选调度仍生效），请先 pause 并确认无在途批次"
                    )
            if _table_exists(conn, "executions"):
                rows = conn.execute(
                    "SELECT id, state, exit_code FROM executions"
                ).fetchall()
                for _run_id, run_state, exit_code in rows:
                    if run_state not in TERMINAL_STATES:
                        raise BackupError(
                            "存在 running、未知或未终结的执行记录，请先暂停并确认无在途批次"
                        )
                    if run_state == "closed" and exit_code is None:
                        raise BackupError(
                            "存在已关闭但缺少退出码的记录，请先确认在途批次结果"
                        )
    except BackupError:
        raise
    except sqlite3.Error:
        raise BackupError("执行库不可读或结构异常，无法确认候选状态") from None
    return {"has_db": True}


# ---------------------------------------------------------------------------
# 来源树采集
# ---------------------------------------------------------------------------


def _capture_tree(source, category, staging, *, state_rules):
    """复制一个来源目录到 staging/<category>，返回 (文件清单, 子目录清单)。"""
    files = []
    directories = []
    base = staging / category

    def visit(source_dir, rel_parts):
        try:
            with os.scandir(source_dir) as iterator:
                entries = sorted(iterator, key=lambda item: item.name)
        except OSError:
            raise BackupError("无法枚举来源目录") from None
        for entry in entries:
            kind = _entry_kind(entry)
            name = entry.name
            parts = rel_parts + (name,)
            rel = "/".join((category, *parts))
            src = source_dir / name
            if kind == "dir":
                _validate_snapshot_path(rel)
                target = base.joinpath(*parts)
                _new_private_dir(target)
                directories.append(rel)
                visit(src, parts)
                continue
            if state_rules:
                if not rel_parts and name == EXECUTION_DB:
                    # 执行库已在上层通过 SQLite backup API 单独快照。
                    continue
                if not rel_parts and name == RUN_MARKER:
                    raise BackupError("备份期间出现运行标记，状态已变化，请暂停后重试")
                if _state_file_skipped(name):
                    continue
            _validate_snapshot_path(rel)
            target = base.joinpath(*parts)
            if state_rules and name.lower().endswith(SQLITE_SUFFIX):
                size, sha256 = _sqlite_backup(src, target)
                files.append(_entry_for(rel, size, sha256, "sqlite-backup"))
                continue
            size, sha256 = _copy_file(src, target)
            files.append(_entry_for(rel, size, sha256, "copy"))

    visit(source, ())
    return files, directories


# ---------------------------------------------------------------------------
# manifest 读写与校验
# ---------------------------------------------------------------------------


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise BackupError("manifest.json 存在重复字段")
        result[key] = value
    return result


def _reject_constant(value):
    raise BackupError("manifest.json 含非标准数值")


def _write_manifest(path, manifest):
    raw = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    with _create_private_file(path) as stream:
        stream.write(raw)
    _chmod(path, 0o600)


def _read_manifest(snapshot):
    path = snapshot / MANIFEST
    if not _lexists(path):
        raise BackupError("备份快照缺少 manifest.json")
    if _kind(path) != "file":
        raise BackupError("manifest.json 必须是普通文件")
    try:
        with _open_regular(path) as stream:
            raw = stream.read(MAX_MANIFEST_BYTES + 1)
    except OSError:
        raise BackupError("无法读取 manifest.json") from None
    if len(raw) > MAX_MANIFEST_BYTES:
        raise BackupError("manifest.json 超出大小限制")
    try:
        text = raw.decode("utf-8")
        return json.loads(
            text, object_pairs_hook=_unique_object, parse_constant=_reject_constant
        )
    except BackupError:
        raise
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise BackupError("manifest.json 不是有效的 JSON 文档") from None


def _validate_manifest(data):
    """校验 manifest 结构、路径规则、父目录完备性与计数，返回 (files, dirs)。"""
    if not isinstance(data, dict) or set(data) != MANIFEST_KEYS:
        raise BackupError("manifest 结构不符合格式版本 1")
    if data["format"] != FORMAT or type(data["version"]) is not int or data["version"] != VERSION:
        raise BackupError("不支持的备份格式版本")
    created = data["created_at"]
    if not isinstance(created, str) or not 1 <= len(created) <= 64:
        raise BackupError("manifest 时间字段无效")
    try:
        stamp = datetime.fromisoformat(created)
    except ValueError:
        raise BackupError("manifest 时间字段无效") from None
    if stamp.tzinfo is None:
        raise BackupError("manifest 时间字段缺少时区")
    raw_files = data["files"]
    raw_dirs = data["directories"]
    raw_counts = data["counts"]
    if not isinstance(raw_files, list) or len(raw_files) > MAX_ENTRIES:
        raise BackupError("manifest 文件清单无效")
    if not isinstance(raw_dirs, list) or len(raw_dirs) > MAX_ENTRIES:
        raise BackupError("manifest 目录清单无效")
    if not isinstance(raw_counts, dict) or set(raw_counts) != set(COUNT_KEYS):
        raise BackupError("manifest 计数无效")
    for key in COUNT_KEYS:
        value = raw_counts[key]
        if type(value) is not int or value < 0:
            raise BackupError("manifest 计数无效")

    files = []
    seen_paths = set()
    for item in raw_files:
        if not isinstance(item, dict) or set(item) != FILE_KEYS:
            raise BackupError("manifest 文件条目格式无效")
        rel = item["path"]
        parts = _validate_snapshot_path(rel)
        if rel in seen_paths:
            raise BackupError("manifest 文件路径重复")
        seen_paths.add(rel)
        size = item["size"]
        sha256 = item["sha256"]
        storage = item["storage"]
        if type(size) is not int or size < 0:
            raise BackupError("manifest 文件大小无效")
        if (
            not isinstance(sha256, str)
            or len(sha256) != 64
            or any(ch not in "0123456789abcdef" for ch in sha256)
        ):
            raise BackupError("manifest 文件摘要无效")
        if storage not in ("copy", "sqlite-backup"):
            raise BackupError("manifest 存储方式无效")
        category = parts[0]
        if category == "reports":
            if len(parts) != 2 or storage != "sqlite-backup":
                raise BackupError("manifest 报告条目无效")
        elif category == "state":
            if not _state_file_allowed(parts):
                raise BackupError("manifest 包含不应备份的 state 文件")
            expected = "sqlite-backup" if parts[-1].lower().endswith(SQLITE_SUFFIX) else "copy"
            if storage != expected:
                raise BackupError("manifest 存储方式与 state 文件类型不一致")
        else:
            if storage != "copy":
                raise BackupError("manifest 运行时文件存储方式无效")
        files.append(_entry_for(rel, size, sha256, storage))

    directories = []
    seen_dirs = set()
    for rel in raw_dirs:
        parts = _validate_snapshot_path(rel)
        if parts[0] not in ("runtime", "state") or len(parts) < 2:
            raise BackupError("manifest 目录条目无效")
        if rel in seen_dirs:
            raise BackupError("manifest 目录路径重复")
        if rel in seen_paths:
            raise BackupError("manifest 目录与文件路径冲突")
        seen_dirs.add(rel)
        directories.append(rel)

    # 文件与目录的父目录必须显式出现在目录清单中（类别根目录 runtime/state/reports 除外）。
    for rel in seen_paths:
        parts = rel.split("/")
        if parts[0] == "reports":
            continue
        for index in range(1, len(parts) - 1):
            if "/".join(parts[: index + 1]) not in seen_dirs:
                raise BackupError("manifest 缺少文件父目录条目")
    for rel in seen_dirs:
        parts = rel.split("/")
        for index in range(1, len(parts) - 1):
            ancestor = "/".join(parts[: index + 1])
            if ancestor not in seen_dirs:
                raise BackupError("manifest 缺少目录父条目")

    counts = _compute_counts(files, directories)
    if counts["reports_files"] != 1:
        raise BackupError("manifest 必须且只能包含一个报告数据库")
    if raw_counts != counts:
        raise BackupError("manifest 计数与文件清单不一致")
    return files, directories


def _verify_snapshot_dir(snapshot):
    """内部全量校验：结构、树一致性、逐文件大小/SHA-256、SQLite 完整性。"""
    snapshot = _absolute(snapshot)
    if _kind(snapshot) != "dir":
        raise BackupError("快照路径必须是真实目录")
    data = _read_manifest(snapshot)
    files, directories = _validate_manifest(data)
    file_paths = {item["path"] for item in files}

    expected_files = file_paths | {MANIFEST}
    expected_dirs = set(CATEGORIES) | set(directories)

    found_files = set()
    found_dirs = set()
    stack = [(snapshot, ())]
    while stack:
        directory, rel_parts = stack.pop()
        try:
            with os.scandir(directory) as iterator:
                entries = list(iterator)
        except OSError:
            raise BackupError("无法枚举备份目录") from None
        for entry in entries:
            kind = _entry_kind(entry)
            parts = rel_parts + (entry.name,)
            rel = "/".join(parts)
            if kind == "dir":
                found_dirs.add(rel)
                stack.append((directory / entry.name, parts))
            else:
                found_files.add(rel)
    if found_files != expected_files or found_dirs != expected_dirs:
        raise BackupError("备份目录与清单不一致：存在缺失、额外或类型异常的条目")

    for item in files:
        rel = item["path"]
        path = snapshot.joinpath(*rel.split("/"))
        size, sha256 = _measure_regular(path)
        if size != item["size"] or sha256 != item["sha256"]:
            raise BackupError("备份文件大小或 SHA-256 与清单不一致")
        if item["storage"] == "sqlite-backup":
            _sqlite_integrity(path)
    inspect_state(snapshot / "state")
    return data


def verify_snapshot(snapshot):
    """全量校验快照并返回不含路径的摘要。"""
    data = _verify_snapshot_dir(snapshot)
    return {
        "ok": True,
        "action": "verify",
        "format": FORMAT,
        "version": VERSION,
        "created_at": data["created_at"],
        "counts": data["counts"],
    }


# ---------------------------------------------------------------------------
# 输出目录准备与发布
# ---------------------------------------------------------------------------


def _ensure_parent(output):
    """确保输出父目录存在；返回本次新建的目录（由深到浅），失败时用于清理。"""
    parent = output.parent
    if _lexists(parent):
        return []
    missing = []
    current = parent
    while not _lexists(current):
        missing.append(current)
        if current.parent == current:
            break
        current = current.parent
    try:
        parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError:
        raise BackupError("无法创建输出目录的父目录") from None
    for path in reversed(missing):
        _chmod(path, 0o700)
    return missing


def _cleanup_created_parents(created):
    for path in created:
        try:
            os.rmdir(os.fspath(path))
        except OSError:
            pass


def _prepare_output(output, *, forbidden_dirs, forbidden_files=()):
    """输出目录必须不存在，且不能落入来源目录/文件内部；返回本次新建的父目录。"""
    if _lexists(output):
        raise BackupError("输出目录已存在，拒绝覆盖")
    resolved_parent = output.parent.resolve()
    plan = resolved_parent / output.name
    for directory in forbidden_dirs:
        resolved = Path(directory).resolve()
        if plan == resolved or plan.is_relative_to(resolved):
            raise BackupError("输出目录不能位于来源或快照目录内部")
    for item in forbidden_files:
        if plan == Path(item).resolve():
            raise BackupError("输出目录不能与来源文件重合")
    return _ensure_parent(output)


def _stage(output, prefix):
    try:
        staging = Path(tempfile.mkdtemp(prefix=prefix, dir=os.fspath(output.parent)))
    except OSError:
        raise BackupError("无法创建临时工作目录") from None
    _chmod(staging, 0o700)
    return staging


def _publish(staging, output):
    if _lexists(output):
        raise BackupError("输出目录已存在，拒绝覆盖")
    try:
        os.rename(os.fspath(staging), os.fspath(output))
    except OSError:
        raise BackupError("无法将结果原子移动到输出目录") from None


# ---------------------------------------------------------------------------
# 备份 / 恢复主流程
# ---------------------------------------------------------------------------


def run_backup(runtime, state, reports, output):
    """持有执行器共享锁完成整份快照，锁忙时快速失败。"""
    state = _absolute(state)
    if _kind(state) != "dir":
        raise BackupError("state 必须是真实目录（不接受链接或特殊文件）")
    with _execution_lock(state) as acquired:
        if not acquired:
            raise BackupError("执行锁正在使用，拒绝开始备份")
        return _run_backup_locked(runtime, state, reports, output)


def _run_backup_locked(runtime, state, reports, output):
    """备份候选目录到新快照目录；成功返回摘要，失败不留半成品输出。"""
    runtime = _absolute(runtime)
    state = _absolute(state)
    reports = _absolute(reports)
    output = _absolute(output)

    if _kind(runtime) != "dir":
        raise BackupError("runtime 必须是真实目录（不接受链接或特殊文件）")
    if _kind(state) != "dir":
        raise BackupError("state 必须是真实目录（不接受链接或特殊文件）")
    if _kind(reports) != "file":
        raise BackupError("reports 必须是 SQLite 普通文件")
    runtime_real = runtime.resolve()
    state_real = state.resolve()
    reports_real = reports.resolve()
    if (
        runtime_real == state_real
        or runtime_real.is_relative_to(state_real)
        or state_real.is_relative_to(runtime_real)
    ):
        raise BackupError("runtime 与 state 必须是互不包含的独立目录")
    if reports_real.is_relative_to(runtime_real) or reports_real.is_relative_to(state_real):
        raise BackupError("reports 文件不能位于 runtime 或 state 目录内部")

    report_parts = _validate_snapshot_path("reports/" + reports.name)
    if len(report_parts) != 2:
        raise BackupError("报告文件名不符合快照命名规则")

    # 先检查候选状态，再做任何写入。
    inspect_state(state)
    created_parents = _prepare_output(
        output,
        forbidden_dirs=(runtime, state),
        forbidden_files=(reports,),
    )
    staging = None
    try:
        staging = _stage(output, ".qdjob-backup-")
        for category in CATEGORIES:
            _new_private_dir(staging / category)

        files = []
        directories = []

        db_source = state / EXECUTION_DB
        if _lexists(db_source):
            target = staging / "state" / EXECUTION_DB
            size, sha256 = _sqlite_backup(db_source, target)
            files.append(
                _entry_for("state/" + EXECUTION_DB, size, sha256, "sqlite-backup")
            )

        state_files, state_dirs = _capture_tree(state, "state", staging, state_rules=True)
        runtime_files, runtime_dirs = _capture_tree(
            runtime, "runtime", staging, state_rules=False
        )
        files.extend(state_files)
        files.extend(runtime_files)
        directories.extend(state_dirs)
        directories.extend(runtime_dirs)

        report_rel = "reports/" + reports.name
        size, sha256 = _sqlite_backup(reports, staging / "reports" / reports.name)
        files.append(_entry_for(report_rel, size, sha256, "sqlite-backup"))

        files.sort(key=lambda item: item["path"])
        directories = sorted(set(directories))
        # 复制期间来源状态若发生变化（启用交接、出现运行标记等），放弃本次快照。
        inspect_state(state)

        manifest = {
            "format": FORMAT,
            "version": VERSION,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "files": files,
            "directories": directories,
            "counts": _compute_counts(files, directories),
        }
        _write_manifest(staging / MANIFEST, manifest)
        # 只有通过全量自检的快照才允许原子发布。
        _verify_snapshot_dir(staging)
        _publish(staging, output)
        staging = None
        return {
            "ok": True,
            "action": "backup",
            "format": FORMAT,
            "version": VERSION,
            "created_at": manifest["created_at"],
            "counts": manifest["counts"],
        }
    except BaseException:
        if staging is not None:
            _remove_tree(staging)
        _cleanup_created_parents(created_parents)
        raise


def restore_snapshot(snapshot, output):
    """仅接受校验通过的快照；恢复到新目录，失败不留半成品。"""
    snapshot = _absolute(snapshot)
    output = _absolute(output)
    if _kind(snapshot) != "dir":
        raise BackupError("快照路径必须是真实目录")
    if _lexists(output):
        raise BackupError("输出目录已存在，拒绝覆盖")
    created_parents = _prepare_output(output, forbidden_dirs=(snapshot,))
    staging = None
    try:
        manifest = _verify_snapshot_dir(snapshot)
        staging = _stage(output, ".qdjob-restore-")
        for category in CATEGORIES:
            _new_private_dir(staging / category)
        for rel in sorted(manifest["directories"], key=lambda item: (item.count("/"), item)):
            _new_private_dir(staging.joinpath(*rel.split("/")))
        for item in manifest["files"]:
            parts = item["path"].split("/")
            source = snapshot.joinpath(*parts)
            target = staging.joinpath(*parts)
            size, sha256 = _copy_file(source, target)
            if size != item["size"] or sha256 != item["sha256"]:
                raise BackupError("恢复后文件大小或 SHA-256 与清单不一致")
        # 保留清单，使恢复目录与快照同构，可再次 verify；随后对恢复结果再做一次全量自检。
        _copy_file(snapshot / MANIFEST, staging / MANIFEST)
        _verify_snapshot_dir(staging)
        _publish(staging, output)
        staging = None
        return {
            "ok": True,
            "action": "restore",
            "format": FORMAT,
            "version": VERSION,
            "created_at": manifest["created_at"],
            "counts": manifest["counts"],
        }
    except BaseException:
        if staging is not None:
            _remove_tree(staging)
        _cleanup_created_parents(created_parents)
        raise


# ---------------------------------------------------------------------------
# 命令行入口
# ---------------------------------------------------------------------------


def _build_parser():
    parser = argparse.ArgumentParser(
        description="6B 二开真实执行器离线备份/校验/恢复（只处理普通文件与 SQLite 一致性快照）"
    )
    commands = parser.add_subparsers(dest="action", required=True)

    save = commands.add_parser("backup", help="从已暂停且无在途批次的候选目录生成新快照")
    save.add_argument("--runtime", required=True, help="来源 runtime 目录（配置、cookie、日志）")
    save.add_argument("--state", required=True, help="来源 state 目录（.qdjob-execution.sqlite3 可选）")
    save.add_argument("--reports", required=True, help="来源 reports SQLite 文件")
    save.add_argument("--output", required=True, help="新快照目录（必须不存在）")

    check = commands.add_parser("verify", help="全量校验快照清单、文件哈希与 SQLite 完整性")
    check.add_argument("--snapshot", required=True, help="待校验快照目录")

    load = commands.add_parser("restore", help="仅在校验通过后恢复到新目录")
    load.add_argument("--snapshot", required=True, help="已校验通过的快照目录")
    load.add_argument("--output", required=True, help="恢复目标目录（必须不存在）")
    return parser


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8")
            except (ValueError, OSError):
                pass
    args = _build_parser().parse_args(argv)
    os.umask(0o077)
    try:
        if args.action == "backup":
            result = run_backup(args.runtime, args.state, args.reports, args.output)
        elif args.action == "verify":
            result = verify_snapshot(args.snapshot)
        else:
            result = restore_snapshot(args.snapshot, args.output)
    except BackupError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error) as exc:
        # 不回显底层异常消息：其中可能带真实路径或数据片段。
        print(
            f"操作失败，请核对来源目录、目标目录与暂停状态（错误类型：{type(exc).__name__}）",
            file=sys.stderr,
        )
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
