"""从运维命令验证报告迁移，所有口令、批次和执行目录均为测试样本。"""

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from runtime.execution import ExecutionGate
from runtime.handover import ScheduleHandover
from runtime.run_history import RunHistory
from test_run_history import MANUAL
from webapp.web_editor import create_app

SCRIPT = Path(__file__).resolve().parents[1] / "deploy" / "observer_data.py"


def run(*args, success=True):
    result = subprocess.run([sys.executable, "-B", "-X", "utf8", SCRIPT, *args],
                            capture_output=True, timeout=15, text=True, encoding="utf8")
    assert result.returncode == (0 if success else 1), (result.stdout, result.stderr)
    assert "test-report-only" not in result.stdout + result.stderr
    return result.stdout


@pytest.fixture
def sources(tmp_path, monkeypatch):
    import webui

    monkeypatch.delenv("QDJOB_WEBUI_PASSWORD", raising=False)
    monkeypatch.setattr("getpass.getpass", lambda _: "test-report-only")
    reports = tmp_path / "reports"
    logs = tmp_path / "input"
    logs.mkdir()
    (logs / "manual_run.log").write_text(MANUAL, encoding="utf8")
    (reports / "history").mkdir(parents=True)
    db = reports / "history/reports.sqlite3"
    history = RunHistory(db, logs)
    history.sync()
    assert history.deliver(lambda _: True)["sent"] == 1
    state = reports / "state"
    assert webui.main(["--init-password", "--workdir", str(state)]) == 0
    create_app(workdir=state, report_db=db)
    (state / "extra").write_bytes(b"ignore me")
    executor = tmp_path / "simulator"
    plan = executor / "mock-plan"
    plan.mkdir(parents=True)
    (plan / "crontab.txt").write_text("23 8 * * *")
    gate = ExecutionGate(executor / "state", [sys.executable, "-c", "raise SystemExit(7)"])
    batch = gate.submit("manual")
    assert gate.wait(batch["id"], 5)["exit_code"] == 7
    ScheduleHandover(gate, plan, "23 8 * * *").pause()
    return reports, executor


def test_restore_preserves_login_history_dedup_and_simulation(sources, tmp_path):
    reports, executor = sources
    backup, data = reports / "../backup", tmp_path / "new"
    run("backup", "--reports", reports, "--execution", executor, "--output", backup)
    run("verify", backup)
    run("restore", backup, "--output", data)
    db = data / "report-data/history/reports.sqlite3"
    state = data / "report-data/state"
    assert not (state / "extra").exists() and list((data / "status").iterdir()) == []
    assert (state / ".webui_secret_key").read_bytes() == (reports / "state/.webui_secret_key").read_bytes()
    if os.name == "posix":
        assert not any(p.stat().st_mode & 0o077 for p in data.rglob("*"))
    web = create_app(workdir=state, report_db=db).test_client()
    assert web.post("/api/auth/login", json={"password": "test-report-only"}).status_code == 200
    assert web.get("/api/runs").json["data"]["totals"]["attention"] == 1
    assert RunHistory(db, None).deliver(lambda _: pytest.fail("重复投递"))["sent"] == 0
    gate = ExecutionGate(data / "execution-data/state", [])
    assert gate.status()["exit_code"] == 7
    assert gate.log.read_bytes() == (executor / "state/logs/manual_run.log").read_bytes()


def test_backup_rejects_unsafe_sources_and_never_overwrites(sources, tmp_path):
    reports, executor = sources
    args = ["backup", "--reports", reports, "--execution", executor, "--output"]
    backup = tmp_path / "backup"
    marker = executor / "state/.qdjob_run.json"
    marker.touch()
    run(*args, backup, success=False)
    marker.unlink()
    run(*args, reports / "nested", success=False)
    assert not (reports / "nested").exists()
    run(*args, backup)
    run(*args, backup, success=False)
    run("restore", backup, "--output", reports, success=False)
    run("restore", backup, "--output", backup / "nested", success=False)
    (backup / "report-data/state/.webui_auth.json").write_bytes(b"broken")
    run("verify", backup, success=False)
    run("restore", backup, "--output", tmp_path / "damaged", success=False)
    assert not (tmp_path / "damaged").exists()
    (reports / "state/.webui_secret_key").write_bytes(b"")
    run(*args, tmp_path / "bad", success=False)
    assert not (tmp_path / "bad").exists()


@pytest.fixture
def stack(tmp_path, sources, monkeypatch):
    from webapp.web_auth import set_password

    monkeypatch.delenv("QDJOB_SIMULATION_DIR", raising=False)
    data = tmp_path / "stack"
    manager = data / "manager"
    manager.mkdir(parents=True)
    set_password("test-manager-only", path=manager / ".manage_auth.json")
    create_app(mode="manage", workdir=manager)
    for source, name in zip(sources, ("report", "executor")):
        source.rename(data / name)
    # 换成模拟栈自己采集的日志和报告，旧版测试仍使用独立的历史数据源。
    logs = data / "executor/state/logs"
    log = logs / "manual_run.log"
    log.write_bytes(log.read_bytes().replace("执行 run=".encode(), "执行 模拟 run=".encode()))
    database = data / "report/history/reports.sqlite3"
    database.unlink()
    RunHistory(database, logs).sync()
    return data


def test_stack_restore_preserves_manager_versions_and_regenerates_switches(stack, tmp_path):
    from core.profiles import ProfileStore

    manager = stack / "manager"
    switches = stack / "switches"
    switches.mkdir()
    store = ProfileStore(manager, simulation_dir=switches)
    store.save_version("7.9.420", 1656, 455)
    store.save_profile("虚构", note="模拟", version=("7.9.420", 1656), tasks={"签到任务": False})
    for suffix in (".1", ".2026-12-12", ".private"):
        (stack / ("executor/state/logs/manual_run.log" + suffix)).write_bytes(b"rotation")
    for path in ("status/stale", "executor/state/.qdjob-control.sqlite3", "manager/.tmp_login/file", "report/state/extra"):
        target = stack / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"exclude")
    backup, data = tmp_path / "backup", tmp_path / "restored"
    result = run("backup-stack", "--data", stack, "--output", backup)
    assert json.loads(result) == {"reports": 1, "executions": 1, "profiles": 1, "versions": 1}
    assert run("verify", backup) == result == run("restore", backup, "--output", data)
    assert not list((data / "status").iterdir()) and not list((data / "switches").iterdir())
    assert not any(p.name in (".qdjob-control.sqlite3", ".profiles.lock", ".tmp_login", "extra") for p in data.rglob("*"))
    assert not any(p.stat().st_mode & 0o077 for p in data.rglob("*"))
    for path in (".manage_auth.json", ".manage-state", "profiles.json", "versions.json"):
        assert (manager / path).read_bytes() == (data / "manager" / path).read_bytes()
    restored = ProfileStore(data / "manager", simulation_dir=data / "switches")
    assert restored.snapshot() == store.snapshot()
    assert (data / "switches/tasks.json").read_bytes() == (switches / "tasks.json").read_bytes()
    web = create_app(mode="manage", workdir=data / "manager").test_client()
    assert web.post("/api/auth/login", json={"password": "test-manager-only"}).status_code == 200
    assert (data / "executor/state/logs/manual_run.log").read_bytes() == (stack / "executor/state/logs/manual_run.log").read_bytes()
    assert {p.name for p in (data / "executor/state/logs").iterdir()} == {
        "manual_run.log", "manual_run.log.1", "manual_run.log.2026-12-12"}
    run("restore", backup, "--output", data, success=False)
    (backup / "manager/profiles.json").write_bytes(b"{}")
    run("restore", backup, "--output", tmp_path / "bad", success=False)
    assert not (tmp_path / "bad").exists()


def test_stack_allows_empty_install_and_rejects_unlisted_files(stack, tmp_path):
    backup, output = tmp_path / "backup", tmp_path / "output"
    (stack / "executor/state/logs/manual_run.log").unlink()
    with sqlite3.connect(stack / "executor/state/.qdjob-execution.sqlite3") as db:
        db.execute("DELETE FROM executions")
    with sqlite3.connect(stack / "report/history/reports.sqlite3") as db:
        db.execute("DELETE FROM runs")
    run("backup-stack", "--data", stack, "--output", backup)
    run("restore", backup, "--output", output)
    assert (output / "executor/state/logs").is_dir()
    assert not (output / "manager/profiles.json").exists()
    (backup / "manager/profiles.json").write_text('{"profiles": []}')
    run("verify", backup, success=False)


def test_stack_requires_stopped_coherent_data_and_ordinary_profiles(stack, tmp_path):
    from runtime.local_files import process_lock

    backup = tmp_path / "backup"

    def rejected():
        run("backup-stack", "--data", stack, "--output", backup, success=False)
        assert not backup.exists()

    with process_lock(stack / "executor/state/.qdjob-service.lock") as acquired:
        assert acquired
        rejected()
    path = stack / "manager/profiles.json"
    path.symlink_to(stack / "report/state/extra")
    rejected()
    path.unlink()
    for row in ({"name": "demo", "login_data": "forbidden"}, {"name": "demo", "tasks": {"other": True}},
                {"name": "demo", "version": {"version": "none", "versioncode": "0"}}):
        path.write_text(json.dumps({"profiles": [row]}))
        rejected()
    path.unlink()
    plan = stack / "executor/mock-plan/crontab.txt"
    plan.write_text("0 1 * * *")
    rejected()
    plan.write_text("23 8 * * *")
    database = stack / "executor/state/.qdjob-execution.sqlite3"
    for sql in ("UPDATE handover SET revision='active'", "UPDATE executions SET state='running'",
                "UPDATE executions SET state='unknown'", "UPDATE executions SET exit_code=NULL",
                "UPDATE executions SET exit_code=0", "UPDATE executions SET id='different'"):
        with sqlite3.connect(database) as db:
            db.execute("UPDATE handover SET revision=NULL")
            db.execute("UPDATE executions SET state='closed',exit_code=7")
            db.execute(sql)
        rejected()


def test_stack_rejects_missing_or_non_simulated_reports(stack, tmp_path):
    for sql in ("UPDATE runs SET report='{}'", "DELETE FROM runs"):
        with sqlite3.connect(stack / "report/history/reports.sqlite3") as db:
            db.execute(sql)
        run("backup-stack", "--data", stack, "--output", tmp_path / "bad", success=False)
        assert not (tmp_path / "bad").exists()
