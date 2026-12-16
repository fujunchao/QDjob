"""真实执行数据备份工具（deploy/real_execution_backup.py）的离线测试。

全部在 pytest 临时目录内构造合成数据，不接触真实运行目录或生产数据库。
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "deploy" / "real_execution_backup.py"

SECRET_CONFIG = "config-secret-不应出现在终端输出"
SECRET_COOKIE = "cookie-secret-不应出现在终端输出"
SECRET_RUNTIME_LOG = "runtime-log-secret-不应出现在终端输出"
SECRET_STATE_LOG = "state-log-secret-不应出现在终端输出"
SECRET_REPORT = "report-payload-secret-不应出现在终端输出"
ALL_SECRETS = (
    SECRET_CONFIG,
    SECRET_COOKIE,
    SECRET_RUNTIME_LOG,
    SECRET_STATE_LOG,
    SECRET_REPORT,
)

EXECUTION_DB = ".qdjob-execution.sqlite3"


def _load_module():
    spec = importlib.util.spec_from_file_location("real_execution_backup_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


backup = _load_module()


# ---------------------------------------------------------------------------
# 合成数据构造
# ---------------------------------------------------------------------------


def create_execution_db(path, *, revision=None, rows=(), handover=True):
    """按 QDjob_editor/runtime/execution.py 与 handover.py 的表结构建合成执行库。"""
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "CREATE TABLE executions (id TEXT PRIMARY KEY, minute INTEGER UNIQUE, state TEXT, exit_code INTEGER)"
        )
        conn.execute("CREATE TABLE execution_meta (id TEXT PRIMARY KEY, runner TEXT)")
        for row in rows:
            conn.execute("INSERT INTO executions VALUES (?,?,?,?)", row)
        if handover:
            conn.execute(
                "CREATE TABLE handover (slot INTEGER PRIMARY KEY, revision TEXT, source TEXT NOT NULL, "
                "expression TEXT NOT NULL, switched INTEGER)"
            )
            conn.execute(
                "INSERT INTO handover VALUES (1,?,?,?,?)",
                (revision, "/legacy/source", "23 8 * * *", 1),
            )
        conn.commit()
    finally:
        conn.close()


def create_control_db(path):
    conn = sqlite3.connect(path)
    try:
        conn.execute("CREATE TABLE operations (id INTEGER PRIMARY KEY, kind TEXT)")
        conn.execute("INSERT INTO operations VALUES (1, 'status')")
        conn.commit()
    finally:
        conn.close()


def create_reports_db(path):
    conn = sqlite3.connect(path)
    try:
        conn.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY, status TEXT, payload TEXT)")
        conn.execute("INSERT INTO runs VALUES (1, 'ok', ?)", (SECRET_REPORT,))
        conn.commit()
    finally:
        conn.close()


def build_source(
    tmp_path,
    *,
    rows=("closed",),
    revision=None,
    handover=True,
    db=True,
    marker=False,
    control=True,
    runtime=True,
):
    """构造 runtime/state/reports 三个来源；rows 可传终态字符串列表或完整执行记录。"""
    runtime_dir = tmp_path / "runtime"
    state_dir = tmp_path / "state"
    reports = tmp_path / "reports.sqlite3"
    state_dir.mkdir(parents=True, exist_ok=True)

    shutil.rmtree(runtime_dir, ignore_errors=True)

    def build_runtime():
        (runtime_dir / "cookies").mkdir(parents=True)
        (runtime_dir / "logs").mkdir()
        (runtime_dir / "empty").mkdir()
        (runtime_dir / "config.json").write_text(
            json.dumps({"token": SECRET_CONFIG}), encoding="utf8"
        )
        (runtime_dir / "cookies" / "cookies.sqlite3").write_text(SECRET_COOKIE, encoding="utf8")
        (runtime_dir / "logs" / "run.log").write_text(SECRET_RUNTIME_LOG + "\n", encoding="utf8")
        (runtime_dir / "blob.bin").write_bytes(b"\x00\x01binary\xff" + SECRET_COOKIE.encode())

    if runtime:
        build_runtime()

    state_dir.mkdir(exist_ok=True)
    (state_dir / "logs").mkdir(exist_ok=True)
    (state_dir / "logs" / "manual_run.log").write_text(SECRET_STATE_LOG + "\n", encoding="utf8")
    (state_dir / ".qdjob-execution.lock").write_text("lock", encoding="utf8")
    (state_dir / ".qdjob-service.lock").write_text("lock", encoding="utf8")

    execution_rows = []
    for index, row in enumerate(rows):
        if isinstance(row, str):
            execution_rows.append((f"run-{index}", 100 + index, row, 0 if row == "closed" else None))
        else:
            execution_rows.append(tuple(row))
    if db:
        create_execution_db(
            state_dir / EXECUTION_DB,
            revision=revision,
            rows=execution_rows,
            handover=handover,
        )
    if control:
        create_control_db(state_dir / ".qdjob-control.sqlite3")
    create_reports_db(reports)
    if marker:
        (state_dir / ".qdjob_run.json").write_text(json.dumps({"pid": 123}), encoding="utf8")
    return SimpleNamespace(
        runtime=runtime_dir,
        state=state_dir,
        reports=reports,
        output=tmp_path / "backup",
        restored=tmp_path / "restored",
    )


def tree_digest(root):
    """记录目录树（含链接类型、目录、文件哈希），用来断言来源未被改动。"""
    root = Path(root)
    result = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            result[rel] = ("link", os.readlink(path))
        elif path.is_dir():
            result[rel] = ("dir",)
        else:
            result[rel] = ("file", hashlib.sha256(path.read_bytes()).hexdigest())
    return result


def leftovers(tmp_path):
    return sorted(p.name for p in tmp_path.iterdir() if p.name.startswith(".qdjob-"))


def make_symlink(target, link, *, directory=False):
    try:
        os.symlink(os.fspath(target), os.fspath(link), target_is_directory=directory)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"当前平台或权限无法创建符号链接：{exc}")


@pytest.mark.skipif(os.name != "nt", reason="Windows 目录联接仅在 Windows 上验证")
def make_junction(link, target):
    completed = subprocess.run(
        ["cmd", "/c", "mklink", "/J", os.fspath(link), os.fspath(target)],
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0 or not os.path.lexists(link):
        pytest.skip("当前环境无法创建 Windows 目录联接")
    return link


def remove_junction(link):
    try:
        os.rmdir(os.fspath(link))
    except OSError:
        pass


def run_cli(*args):
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, os.fspath(SCRIPT), *(os.fspath(item) for item in args)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=os.fspath(ROOT),
        env=env,
    )


def manifest_of(snapshot):
    return json.loads((Path(snapshot) / "manifest.json").read_text("utf8"))


def save_manifest(snapshot, manifest):
    (Path(snapshot) / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8"
    )


def file_entry(manifest, rel):
    for item in manifest["files"]:
        if item["path"] == rel:
            return item
    raise AssertionError(f"清单缺少条目：{rel}")


def flip_hex(text):
    return text[:-1] + ("1" if text[-1] != "1" else "0")


# ---------------------------------------------------------------------------
# 成功路径
# ---------------------------------------------------------------------------


def test_backup_verify_restore_roundtrip(tmp_path):
    source = build_source(tmp_path)
    before_runtime = tree_digest(source.runtime)
    before_state = tree_digest(source.state)

    summary = backup.run_backup(source.runtime, source.state, source.reports, source.output)
    assert summary["ok"] is True and summary["action"] == "backup"
    counts = summary["counts"]
    assert counts == {
        "runtime_files": 4,
        "state_files": 3,
        "reports_files": 1,
        "copied_files": 5,
        "sqlite_databases": 3,
        "directories": 4,
        "total_bytes": counts["total_bytes"],
    }

    manifest = manifest_of(source.output)
    by_path = {item["path"]: item for item in manifest["files"]}
    assert by_path["state/.qdjob-execution.sqlite3"]["storage"] == "sqlite-backup"
    assert by_path["state/.qdjob-control.sqlite3"]["storage"] == "sqlite-backup"
    assert by_path["state/logs/manual_run.log"]["storage"] == "copy"
    # runtime 全部普通文件按原样复制，即使名字以 .sqlite3 结尾也不做 DB 解析。
    assert by_path["runtime/cookies/cookies.sqlite3"]["storage"] == "copy"
    assert by_path["reports/reports.sqlite3"]["storage"] == "sqlite-backup"
    assert not any(
        path.endswith(".lock")
        or path.endswith(".qdjob_run.json")
        or path.endswith(("-wal", "-shm", "-journal"))
        for path in by_path
    )
    assert manifest["counts"] == counts
    assert sum(item["size"] for item in manifest["files"]) == counts["total_bytes"]
    assert str(tmp_path) not in (source.output / "manifest.json").read_text("utf8")
    # 备份不修改来源。
    assert tree_digest(source.runtime) == before_runtime
    assert tree_digest(source.state) == before_state

    checked = backup.verify_snapshot(source.output)
    assert checked["ok"] is True and checked["action"] == "verify"
    assert checked["counts"] == counts

    restored = backup.restore_snapshot(source.output, source.restored)
    assert restored["ok"] is True and restored["action"] == "restore"
    assert restored["counts"] == counts

    # 恢复后每个文件与清单中的大小/SHA-256 完全一致。
    for rel, item in by_path.items():
        data = (source.restored / rel).read_bytes()
        assert len(data) == item["size"]
        assert hashlib.sha256(data).hexdigest() == item["sha256"]
    # runtime 内容与来源逐字节一致（含二进制文件与空目录）。
    for src_file in source.runtime.rglob("*"):
        if src_file.is_file():
            rel = src_file.relative_to(source.runtime)
            assert (source.restored / "runtime" / rel).read_bytes() == src_file.read_bytes()
    assert (source.restored / "runtime" / "empty").is_dir()
    assert (source.restored / "state" / "logs").is_dir()
    assert not (source.restored / "state" / ".qdjob-execution.lock").exists()
    assert not (source.restored / "state" / ".qdjob-service.lock").exists()
    assert not (source.restored / "state" / ".qdjob_run.json").exists()
    assert not any(
        p.name.endswith(("-wal", "-shm", "-journal"))
        for p in (source.restored / "state").iterdir()
    )

    # 报告库可读、内容一致。
    with closing(sqlite3.connect(source.restored / "reports" / "reports.sqlite3")) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert conn.execute("SELECT id, status, payload FROM runs").fetchall() == [
            (1, "ok", SECRET_REPORT)
        ]
    # 执行库与控制库可读，内容一致。
    with closing(sqlite3.connect(source.restored / "state" / EXECUTION_DB)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert conn.execute(
            "SELECT id, state, exit_code FROM executions ORDER BY id"
        ).fetchall() == [("run-0", "closed", 0)]
    with closing(sqlite3.connect(source.restored / "state" / ".qdjob-control.sqlite3")) as conn:
        assert conn.execute("SELECT kind FROM operations").fetchall() == [("status",)]
    with closing(sqlite3.connect(source.restored / "state" / EXECUTION_DB)) as conn:
        assert conn.execute("SELECT revision FROM handover WHERE slot=1").fetchone() == (None,)

    # 恢复目录与快照同构，可再次 verify；恢复不改动快照。
    assert backup.verify_snapshot(source.restored)["counts"] == counts
    assert manifest_of(source.restored) == manifest
    assert not leftovers(tmp_path)


def test_start_error_is_terminal_and_allowed(tmp_path):
    source = build_source(tmp_path, rows=["start_error"])
    summary = backup.run_backup(source.runtime, source.state, source.reports, source.output)
    assert summary["ok"] is True
    assert backup.verify_snapshot(source.output)["counts"] == summary["counts"]


def test_backup_allows_never_started_state_without_database(tmp_path):
    source = build_source(tmp_path, db=False, control=False, runtime=False)
    # 完全空的 state（从未启动的新 state），没有执行库。
    shutil.rmtree(source.state)
    source.state.mkdir()
    (source.runtime).mkdir()
    summary = backup.run_backup(source.runtime, source.state, source.reports, source.output)
    assert summary["ok"] is True
    assert summary["counts"]["state_files"] == 0
    assert summary["counts"]["runtime_files"] == 0
    manifest = manifest_of(source.output)
    assert not any(item["path"].startswith("state/") for item in manifest["files"])
    assert backup.verify_snapshot(source.output)["counts"] == summary["counts"]
    restored = backup.restore_snapshot(source.output, source.restored)
    assert restored["ok"] is True
    assert (source.restored / "state").is_dir()
    assert list((source.restored / "state").iterdir()) == []
    with closing(sqlite3.connect(source.restored / "reports" / "reports.sqlite3")) as conn:
        assert conn.execute("SELECT count(*) FROM runs").fetchone() == (1,)


def test_wal_mode_database_is_snapshotted_consistently_without_sidecars(tmp_path):
    source = build_source(tmp_path)
    db_path = source.state / EXECUTION_DB
    db_path.unlink()
    writer = sqlite3.connect(db_path)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute(
        "CREATE TABLE executions (id TEXT PRIMARY KEY, minute INTEGER UNIQUE, state TEXT, exit_code INTEGER)"
    )
    writer.execute("CREATE TABLE execution_meta (id TEXT PRIMARY KEY, runner TEXT)")
    writer.execute(
        "CREATE TABLE handover (slot INTEGER PRIMARY KEY, revision TEXT, source TEXT NOT NULL, "
        "expression TEXT NOT NULL, switched INTEGER)"
    )
    writer.execute("INSERT INTO handover VALUES (1,NULL,?,?,1)", ("/legacy/source", "23 8 * * *"))
    writer.execute("INSERT INTO executions VALUES ('wal-1', 201, 'closed', 0)")
    writer.commit()
    writer.execute("INSERT INTO executions VALUES ('wal-2', 202, 'closed', 7)")
    writer.commit()
    wal = Path(os.fspath(db_path) + "-wal")
    assert wal.exists() and wal.stat().st_size > 0
    try:
        summary = backup.run_backup(source.runtime, source.state, source.reports, source.output)
        manifest = manifest_of(source.output)
        paths = {item["path"] for item in manifest["files"]}
        assert "state/.qdjob-execution.sqlite3" in paths
        assert not any(path.endswith(("-wal", "-shm", "-journal")) for path in paths)
        assert not any(
            p.name.endswith(("-wal", "-shm", "-journal")) for p in (source.output / "state").iterdir()
        )
        assert summary["counts"]["state_files"] == 3
    finally:
        writer.close()
    assert backup.verify_snapshot(source.output)["ok"] is True
    backup.restore_snapshot(source.output, source.restored)
    with closing(sqlite3.connect(source.restored / "state" / EXECUTION_DB)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert conn.execute(
            "SELECT id, state, exit_code FROM executions ORDER BY id"
        ).fetchall() == [("wal-1", "closed", 0), ("wal-2", "closed", 7)]
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "delete"


# ---------------------------------------------------------------------------
# 暂停状态门禁
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rows",
    [
        [("run-1", 301, "running", None)],
        [("run-1", 301, "unknown", None)],
        [("run-1", 301, None, None)],
        [("run-1", 301, "paused-ish", None)],
        [("run-1", 301, "closed", None)],
        [("run-ok", 300, "closed", 0), ("run-2", 302, "running", None)],
    ],
    ids=["running", "unknown", "null-state", "unrecognized", "closed-without-exit", "closed-plus-running"],
)
def test_backup_rejects_inflight_or_unknown_execution(tmp_path, rows):
    source = build_source(tmp_path, rows=rows)
    before_state = tree_digest(source.state)
    with pytest.raises(backup.BackupError) as error:
        backup.run_backup(source.runtime, source.state, source.reports, source.output)
    assert "暂停" in str(error.value) or "在途" in str(error.value)
    assert not source.output.exists()
    assert leftovers(tmp_path) == []
    assert tree_digest(source.state) == before_state


def test_backup_refuses_to_run_while_execution_supervisor_holds_shared_lock(tmp_path):
    from runtime.local_files import process_lock

    source = build_source(tmp_path)
    before_state = tree_digest(source.state)
    with process_lock(source.state / ".qdjob-execution.lock") as acquired:
        assert acquired
        with pytest.raises(backup.BackupError, match="执行锁"):
            backup.run_backup(source.runtime, source.state, source.reports, source.output)
    assert not source.output.exists()
    assert tree_digest(source.state) == before_state
    assert leftovers(tmp_path) == []


def test_backup_rechecks_staged_execution_database_before_publish(tmp_path, monkeypatch):
    source = build_source(tmp_path)
    original = backup._sqlite_backup

    def snapshot_with_interleaved_running_row(db_source, target):
        result = original(db_source, target)
        if Path(db_source) == source.state / EXECUTION_DB:
            with closing(sqlite3.connect(target)) as conn:
                conn.execute("UPDATE executions SET state='running', exit_code=NULL")
                conn.commit()
            size, digest = backup._measure_regular(target)
            return size, digest
        return result

    monkeypatch.setattr(backup, "_sqlite_backup", snapshot_with_interleaved_running_row)
    with pytest.raises(backup.BackupError, match="运行中|在途|未知|未终结"):
        backup.run_backup(source.runtime, source.state, source.reports, source.output)
    assert not source.output.exists()
    assert leftovers(tmp_path) == []


@pytest.mark.parametrize("revision", ["0123456789abcdef0123456789abcdef", " "])
def test_backup_rejects_active_handover_revision(tmp_path, revision):
    source = build_source(tmp_path, revision=revision)
    with pytest.raises(backup.BackupError, match="revision"):
        backup.run_backup(source.runtime, source.state, source.reports, source.output)
    assert not source.output.exists()


def test_backup_rejects_run_marker_file_and_directory(tmp_path):
    for kind in ("file", "dir"):
        source = build_source(tmp_path / kind, marker=False)
        marker = source.state / ".qdjob_run.json"
        if kind == "file":
            marker.write_text(json.dumps({"pid": 1}), encoding="utf8")
        else:
            marker.mkdir()
        with pytest.raises(backup.BackupError, match="运行标记"):
            backup.run_backup(source.runtime, source.state, source.reports, source.output)
        assert not source.output.exists()


def test_backup_allows_state_without_handover_table(tmp_path):
    source = build_source(tmp_path, handover=False)
    summary = backup.run_backup(source.runtime, source.state, source.reports, source.output)
    assert summary["ok"] is True


def test_backup_rejects_corrupt_execution_database(tmp_path):
    source = build_source(tmp_path)
    (source.state / EXECUTION_DB).write_bytes(b"this is not a sqlite database")
    with pytest.raises(backup.BackupError):
        backup.run_backup(source.runtime, source.state, source.reports, source.output)
    assert not source.output.exists()


def test_backup_rejects_stale_sidecar_without_main_database(tmp_path):
    source = build_source(tmp_path, db=False, control=False)
    (source.state / (EXECUTION_DB + "-wal")).write_bytes(b"stale-wal")
    with pytest.raises(backup.BackupError):
        backup.run_backup(source.runtime, source.state, source.reports, source.output)
    assert not source.output.exists()


# ---------------------------------------------------------------------------
# 输出目录保护与失败清理
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("existing", ["dir", "file"])
def test_backup_refuses_existing_output(tmp_path, existing):
    source = build_source(tmp_path)
    if existing == "dir":
        source.output.mkdir()
        sentinel = source.output / "keep.txt"
        sentinel.write_text("keep", encoding="utf8")
    else:
        source.output.write_text("keep", encoding="utf8")
        sentinel = source.output
    with pytest.raises(backup.BackupError, match="已存在"):
        backup.run_backup(source.runtime, source.state, source.reports, source.output)
    if existing == "dir":
        assert sentinel.read_text("utf8") == "keep"
        assert sorted(p.name for p in source.output.iterdir()) == ["keep.txt"]
    else:
        assert sentinel.read_text("utf8") == "keep"
    assert leftovers(tmp_path) == []


def test_restore_refuses_existing_output(tmp_path):
    source = build_source(tmp_path)
    backup.run_backup(source.runtime, source.state, source.reports, source.output)
    source.restored.mkdir()
    sentinel = source.restored / "keep.txt"
    sentinel.write_text("keep", encoding="utf8")
    with pytest.raises(backup.BackupError, match="已存在"):
        backup.restore_snapshot(source.output, source.restored)
    assert sentinel.read_text("utf8") == "keep"
    assert sorted(p.name for p in source.restored.iterdir()) == ["keep.txt"]
    assert leftovers(tmp_path) == []


def test_backup_rejects_output_inside_source_and_overlapping_sources(tmp_path):
    source = build_source(tmp_path)
    nested = source.runtime / "snapshot"
    with pytest.raises(backup.BackupError):
        backup.run_backup(source.runtime, source.state, source.reports, nested)
    assert not nested.exists()
    with pytest.raises(backup.BackupError):
        backup.run_backup(source.runtime, source.runtime, source.reports, source.output)
    assert not source.output.exists()


def test_restore_rejects_output_inside_snapshot(tmp_path):
    source = build_source(tmp_path)
    backup.run_backup(source.runtime, source.state, source.reports, source.output)
    target = source.output / "restored-inside"
    with pytest.raises(backup.BackupError):
        backup.restore_snapshot(source.output, target)
    assert not target.exists()


def test_failed_backup_leaves_no_partial_output_or_temp_files(tmp_path):
    source = build_source(tmp_path)
    source.reports.write_bytes(b"not a sqlite database at all")
    before_runtime = tree_digest(source.runtime)
    before_state = tree_digest(source.state)
    with pytest.raises(backup.BackupError):
        backup.run_backup(source.runtime, source.state, source.reports, source.output)
    assert not source.output.exists()
    assert leftovers(tmp_path) == []
    assert tree_digest(source.runtime) == before_runtime
    assert tree_digest(source.state) == before_state


def test_failed_backup_cleans_newly_created_parent_dirs(tmp_path):
    source = build_source(tmp_path)
    source.reports.write_bytes(b"not a sqlite database at all")
    target = tmp_path / "new-parent" / "backup-out"
    with pytest.raises(backup.BackupError):
        backup.run_backup(source.runtime, source.state, source.reports, target)
    assert not (tmp_path / "new-parent").exists()


# ---------------------------------------------------------------------------
# 篡改检测
# ---------------------------------------------------------------------------


def test_verify_detects_modified_file_and_restore_refuses(tmp_path):
    source = build_source(tmp_path)
    backup.run_backup(source.runtime, source.state, source.reports, source.output)
    target = source.output / "runtime" / "logs" / "run.log"
    target.write_bytes(target.read_bytes() + b"tampered")
    with pytest.raises(backup.BackupError, match="SHA-256|大小"):
        backup.verify_snapshot(source.output)
    with pytest.raises(backup.BackupError):
        backup.restore_snapshot(source.output, source.restored)
    assert not source.restored.exists()
    assert leftovers(tmp_path) == []


def _tamper_hash(manifest):
    item = file_entry(manifest, "runtime/logs/run.log")
    item["sha256"] = flip_hex(item["sha256"])


def _tamper_size(manifest):
    file_entry(manifest, "runtime/config.json")["size"] += 1


def _tamper_counts(manifest):
    manifest["counts"]["total_bytes"] += 1


def _tamper_counts_bool(manifest):
    manifest["counts"]["runtime_files"] = True


def _tamper_version(manifest):
    manifest["version"] = 2


def _tamper_format(manifest):
    manifest["format"] = "other-backup-format"


def _tamper_unknown_field(manifest):
    manifest["extra"] = "unexpected"


def _tamper_remove_entry(manifest):
    manifest["files"].remove(file_entry(manifest, "runtime/config.json"))


def _tamper_add_missing_entry(manifest):
    entry = file_entry(manifest, "runtime/config.json")
    ghost = dict(entry, path="runtime/ghost.txt", size=0, sha256=hashlib.sha256(b"").hexdigest())
    manifest["files"].append(ghost)


def _tamper_extra_directory_entry(manifest):
    manifest["directories"].append("runtime/ghost-dir")
    manifest["counts"]["directories"] += 1


def _tamper_path_traversal(manifest):
    file_entry(manifest, "runtime/config.json")["path"] = "runtime/../escape.json"


def _tamper_sqlite_storage(manifest):
    file_entry(manifest, "reports/reports.sqlite3")["storage"] = "copy"


def _tamper_state_scope(manifest):
    # 清单不允许把锁文件、运行标记或 WAL 旁路文件列入恢复范围。
    entry = file_entry(manifest, "state/logs/manual_run.log")
    entry["path"] = "state/.qdjob_run.json"


TAMPERERS = [
    ("hash", _tamper_hash),
    ("size", _tamper_size),
    ("counts", _tamper_counts),
    ("counts-bool", _tamper_counts_bool),
    ("version", _tamper_version),
    ("format", _tamper_format),
    ("unknown-field", _tamper_unknown_field),
    ("remove-entry", _tamper_remove_entry),
    ("add-missing-entry", _tamper_add_missing_entry),
    ("extra-directory", _tamper_extra_directory_entry),
    ("path-traversal", _tamper_path_traversal),
    ("sqlite-storage", _tamper_sqlite_storage),
    ("state-scope", _tamper_state_scope),
]


@pytest.mark.parametrize("mutator", [item[1] for item in TAMPERERS], ids=[item[0] for item in TAMPERERS])
def test_verify_detects_manifest_tampering_and_restore_refuses(tmp_path, mutator):
    source = build_source(tmp_path)
    backup.run_backup(source.runtime, source.state, source.reports, source.output)
    manifest = manifest_of(source.output)
    mutator(manifest)
    save_manifest(source.output, manifest)
    with pytest.raises(backup.BackupError):
        backup.verify_snapshot(source.output)
    with pytest.raises(backup.BackupError):
        backup.restore_snapshot(source.output, source.restored)
    assert not source.restored.exists()
    assert leftovers(tmp_path) == []


def test_verify_detects_unexpected_extra_file(tmp_path):
    source = build_source(tmp_path)
    backup.run_backup(source.runtime, source.state, source.reports, source.output)
    (source.output / "runtime" / "unexpected.bin").write_bytes(b"extra")
    with pytest.raises(backup.BackupError, match="清单不一致|清单外"):
        backup.verify_snapshot(source.output)


def test_verify_detects_missing_file(tmp_path):
    source = build_source(tmp_path)
    backup.run_backup(source.runtime, source.state, source.reports, source.output)
    (source.output / "reports" / "reports.sqlite3").unlink()
    with pytest.raises(backup.BackupError, match="清单不一致|缺失"):
        backup.verify_snapshot(source.output)


def test_verify_detects_corrupt_sqlite_even_if_manifest_matches(tmp_path):
    source = build_source(tmp_path)
    backup.run_backup(source.runtime, source.state, source.reports, source.output)
    target = source.output / "reports" / "reports.sqlite3"
    garbage = b"corrupted-sqlite-file" * 64
    target.write_bytes(garbage)
    manifest = manifest_of(source.output)
    item = file_entry(manifest, "reports/reports.sqlite3")
    old_size = item["size"]
    item["size"] = len(garbage)
    item["sha256"] = hashlib.sha256(garbage).hexdigest()
    manifest["counts"]["total_bytes"] += len(garbage) - old_size
    save_manifest(source.output, manifest)
    with pytest.raises(backup.BackupError, match="SQLite"):
        backup.verify_snapshot(source.output)


@pytest.mark.parametrize(
    "raw",
    [
        "{",
        "[]",
        '{"format": "qdjob-real-execution-backup", "format": "qdjob-real-execution-backup"}',
        '{"format":"qdjob-real-execution-backup","version":1,"created_at":"2026-12-15T00:00:00Z",'
        '"files":[],"directories":[],"counts":{}}',
        '{"format":"qdjob-real-execution-backup","version":1,"created_at":"2026-12-15T00:00:00",'
        '"files":[],"directories":[],"counts":{}}',
    ],
    ids=["truncated", "not-object", "duplicate-key", "empty-collections", "naive-time"],
)
def test_verify_rejects_malformed_manifest(tmp_path, raw):
    source = build_source(tmp_path)
    backup.run_backup(source.runtime, source.state, source.reports, source.output)
    (source.output / "manifest.json").write_text(raw, encoding="utf8")
    with pytest.raises(backup.BackupError):
        backup.verify_snapshot(source.output)


# ---------------------------------------------------------------------------
# 链接与特殊文件
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["file", "dir"])
def test_backup_rejects_symlink_in_runtime(tmp_path, kind):
    source = build_source(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    if kind == "file":
        target = outside / "secret.txt"
        target.write_text("outside-secret", encoding="utf8")
        make_symlink(target, source.runtime / "linked.txt")
    else:
        (outside / "secret.txt").write_text("outside-secret", encoding="utf8")
        make_symlink(outside, source.runtime / "linked-dir", directory=True)
    with pytest.raises(backup.BackupError, match="符号链接|重解析点"):
        backup.run_backup(source.runtime, source.state, source.reports, source.output)
    assert not source.output.exists()
    assert leftovers(tmp_path) == []


def test_backup_rejects_symlink_in_state(tmp_path):
    source = build_source(tmp_path)
    outside = tmp_path / "outside.txt"
    outside.write_text("outside-secret", encoding="utf8")
    make_symlink(outside, source.state / "linked-state-file")
    with pytest.raises(backup.BackupError, match="符号链接|重解析点"):
        backup.run_backup(source.runtime, source.state, source.reports, source.output)
    assert not source.output.exists()


def test_backup_rejects_symlink_root_and_reports(tmp_path):
    source = build_source(tmp_path)
    real_runtime = tmp_path / "real-runtime"
    source.runtime.rename(real_runtime)
    make_symlink(real_runtime, source.runtime, directory=True)
    with pytest.raises(backup.BackupError):
        backup.run_backup(source.runtime, source.state, source.reports, source.output)
    assert not source.output.exists()

    source2 = build_source(tmp_path / "second")
    real_reports = tmp_path / "real-reports.sqlite3"
    source2.reports.rename(real_reports)
    make_symlink(real_reports, source2.reports)
    with pytest.raises(backup.BackupError):
        backup.run_backup(source2.runtime, source2.state, source2.reports, source2.output)
    assert not source2.output.exists()


def test_verify_rejects_symlink_in_snapshot_even_with_matching_content(tmp_path):
    source = build_source(tmp_path)
    backup.run_backup(source.runtime, source.state, source.reports, source.output)
    target = source.output / "runtime" / "logs" / "run.log"
    outside = tmp_path / "same-content.log"
    outside.write_bytes(target.read_bytes())
    target.unlink()
    make_symlink(outside, target)
    with pytest.raises(backup.BackupError, match="符号链接|重解析点"):
        backup.verify_snapshot(source.output)
    with pytest.raises(backup.BackupError):
        backup.restore_snapshot(source.output, source.restored)
    assert not source.restored.exists()


def test_verify_rejects_extra_symlink_in_snapshot(tmp_path):
    source = build_source(tmp_path)
    backup.run_backup(source.runtime, source.state, source.reports, source.output)
    outside = tmp_path / "outside-dir"
    outside.mkdir()
    make_symlink(outside, source.output / "runtime" / "extra-link", directory=True)
    with pytest.raises(backup.BackupError, match="符号链接|重解析点"):
        backup.verify_snapshot(source.output)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="命名管道仅 POSIX 支持")
def test_backup_rejects_special_file_fifo(tmp_path):
    source = build_source(tmp_path)
    os.mkfifo(source.runtime / "pipe")
    with pytest.raises(backup.BackupError, match="特殊文件"):
        backup.run_backup(source.runtime, source.state, source.reports, source.output)
    assert not source.output.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows 目录联接仅在 Windows 上验证")
def test_backup_rejects_windows_junction_in_runtime(tmp_path):
    source = build_source(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("outside-secret", encoding="utf8")
    junction = source.runtime / "junction"
    make_junction(junction, outside)
    try:
        with pytest.raises(backup.BackupError, match="重解析点|符号链接"):
            backup.run_backup(source.runtime, source.state, source.reports, source.output)
        assert not source.output.exists()
    finally:
        remove_junction(junction)


@pytest.mark.skipif(os.name != "nt", reason="Windows 目录联接仅在 Windows 上验证")
def test_backup_rejects_windows_junction_as_source_root(tmp_path):
    source = build_source(tmp_path)
    real_runtime = tmp_path / "real-runtime"
    source.runtime.rename(real_runtime)
    junction = source.runtime
    make_junction(junction, real_runtime)
    try:
        with pytest.raises(backup.BackupError, match="重解析点|符号链接"):
            backup.run_backup(source.runtime, source.state, source.reports, source.output)
        assert not source.output.exists()
    finally:
        remove_junction(junction)


@pytest.mark.skipif(os.name != "posix", reason="POSIX 权限位断言仅在类 Unix 平台执行")
def test_posix_permissions_are_tightened(tmp_path):
    source = build_source(tmp_path)
    backup.run_backup(source.runtime, source.state, source.reports, source.output)

    def assert_tree_modes(root):
        assert stat.S_IMODE(os.stat(root).st_mode) == 0o700
        for path in Path(root).rglob("*"):
            if path.is_dir():
                assert stat.S_IMODE(path.stat().st_mode) == 0o700, path
            else:
                assert stat.S_IMODE(path.stat().st_mode) == 0o600, path

    assert_tree_modes(source.output)
    backup.restore_snapshot(source.output, source.restored)
    assert_tree_modes(source.restored)


# ---------------------------------------------------------------------------
# 命令行
# ---------------------------------------------------------------------------


def test_cli_backup_verify_restore_prints_only_summary(tmp_path):
    source = build_source(tmp_path)
    saved = run_cli(
        "backup",
        "--runtime", source.runtime,
        "--state", source.state,
        "--reports", source.reports,
        "--output", source.output,
    )
    assert saved.returncode == 0, saved.stderr
    payload = json.loads(saved.stdout)
    assert payload["ok"] is True and payload["action"] == "backup"
    assert payload["counts"]["reports_files"] == 1
    assert "\n" not in saved.stdout.strip()
    for secret in ALL_SECRETS:
        assert secret not in saved.stdout and secret not in saved.stderr
    assert str(tmp_path) not in saved.stdout
    assert "source" not in payload

    checked = run_cli("verify", "--snapshot", source.output)
    assert checked.returncode == 0, checked.stderr
    assert json.loads(checked.stdout)["action"] == "verify"
    for secret in ALL_SECRETS:
        assert secret not in checked.stdout and secret not in checked.stderr

    loaded = run_cli("restore", "--snapshot", source.output, "--output", source.restored)
    assert loaded.returncode == 0, loaded.stderr
    assert json.loads(loaded.stdout)["action"] == "restore"
    for secret in ALL_SECRETS:
        assert secret not in loaded.stdout and secret not in loaded.stderr
    with closing(sqlite3.connect(source.restored / "reports" / "reports.sqlite3")) as conn:
        assert conn.execute("SELECT payload FROM runs").fetchone() == (SECRET_REPORT,)

    # 输出已存在：非零退出、stdout 为空、错误提示不泄漏内容与绝对路径。
    again = run_cli(
        "backup",
        "--runtime", source.runtime,
        "--state", source.state,
        "--reports", source.reports,
        "--output", source.output,
    )
    assert again.returncode == 1
    assert again.stdout == ""
    assert "已存在" in again.stderr
    assert str(tmp_path) not in again.stderr
    for secret in ALL_SECRETS:
        assert secret not in again.stderr


def test_cli_rejects_inflight_state_and_tampered_snapshot(tmp_path):
    source = build_source(tmp_path, rows=["running"])
    rejected = run_cli(
        "backup",
        "--runtime", source.runtime,
        "--state", source.state,
        "--reports", source.reports,
        "--output", source.output,
    )
    assert rejected.returncode == 1
    assert rejected.stdout == ""
    assert "暂停" in rejected.stderr or "在途" in rejected.stderr
    assert not source.output.exists()

    # 合法备份后篡改，CLI verify/restore 均失败。
    source2 = build_source(tmp_path / "second")
    assert run_cli(
        "backup",
        "--runtime", source2.runtime,
        "--state", source2.state,
        "--reports", source2.reports,
        "--output", source2.output,
    ).returncode == 0
    target = source2.output / "runtime" / "logs" / "run.log"
    target.write_bytes(target.read_bytes() + b"tamper")
    bad_verify = run_cli("verify", "--snapshot", source2.output)
    assert bad_verify.returncode == 1 and bad_verify.stdout == ""
    bad_restore = run_cli("restore", "--snapshot", source2.output, "--output", source2.restored)
    assert bad_restore.returncode == 1 and bad_restore.stdout == ""
    assert not source2.restored.exists()
    assert leftovers(tmp_path / "second") == []
