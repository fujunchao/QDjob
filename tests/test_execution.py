"""仅运行临时目录中的模拟执行器，独立验证互斥和结果回收。"""

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
from runtime.run_history import RunHistory
from runtime.run_manager import ExecutionGate


def test_busy_after_restart_and_minute_guard(tmp_path):
    runner = tmp_path / "simulator.py"
    runner.write_text(
        """import time
from pathlib import Path
print('2026-12-13 09:47:05 - INFO - 开始处理用户: 测试')
print('2026-12-13 09:47:10 - INFO - 开始执行任务: 签到任务')
for _ in range(300):
    if Path('release').exists():
        break
    time.sleep(.02)
print('2026-12-13 09:47:11 - INFO - 任务[签到任务]执行完成: 成功')
""",
        encoding="utf8",
    )
    command = [sys.executable, "-X", "utf8", str(runner)]

    def clock():
        return 1797123600

    gate = ExecutionGate(tmp_path, command, clock=clock)
    first = gate.submit("manual")
    assert first["ok"]
    other = ExecutionGate(tmp_path, command, clock=clock)
    assert other.submit("scheduled")["reason"] == "busy"
    assert other.status()["running"]
    assert gate.wait(first["id"], timeout=0)["state"] == "running"
    (tmp_path / "release").touch()
    assert gate.wait(first["id"], timeout=5)["exit_code"] == 0
    assert not other.status()["running"]
    assert other.submit("scheduled")["reason"] == "duplicate"
    result = RunHistory(tmp_path / "db", tmp_path / "logs").query()["items"][0]
    assert (result["trigger"], result["process"], result["outcome"]) == (
        "manual",
        "normal",
        "complete",
    )


def test_config_patch_preserves_unknown_fields_and_rollback(tmp_path, monkeypatch):
    from core.web_config import export_task_changes

    original = {
        "meta": [123],
        "users": [
            {
                "username": "甲甲",
                "tasks": {"签到任务": True, "游戏中心任务": False},
                "future": 1,
            },
            {"username": "乙乙", "other": "原样保留"},
        ],
    }
    original_file = tmp_path / "config.json"
    original_file.write_text(json.dumps(original), encoding="utf8")
    output = tmp_path / "draft.json"
    export_task_changes(original_file, output, "甲甲", {"签到任务": False})
    draft = json.loads(output.read_text(encoding="utf8"))
    assert draft["users"][0]["tasks"] == {"签到任务": False, "游戏中心任务": False}
    assert draft["users"][0]["future"] == 1
    assert draft["users"][1] == original["users"][1] and draft["meta"] == original["meta"]
    assert json.loads(original_file.read_text(encoding="utf8")) == original

    with pytest.raises(ValueError):
        export_task_changes(original_file, output, "甲甲", {"无效任务": False})
    assert json.loads(output.read_text(encoding="utf8")) == draft
    with pytest.raises(ValueError):
        export_task_changes(original_file, original_file, "甲甲", {"签到任务": False})

    def fail_replace(*args):
        raise PermissionError("模拟无法替换文件")

    monkeypatch.setattr("core.web_config.os.replace", fail_replace)
    with pytest.raises(PermissionError):
        export_task_changes(original_file, output, "甲甲", {"签到任务": True})
    assert json.loads(original_file.read_text(encoding="utf8")) == original
    assert json.loads(output.read_text(encoding="utf8")) == draft
    assert not list(tmp_path.glob(".tmp_*"))


def test_failed_process_allows_later_minute(tmp_path):
    now = [1797123600]
    gate = ExecutionGate(tmp_path, [sys.executable, "-c", "raise SystemExit(9)"], clock=lambda: now[0])
    first = gate.submit("scheduled")
    assert gate.wait(first["id"], timeout=5)["exit_code"] == 9
    now[0] += 60
    next_gate = ExecutionGate(tmp_path, [sys.executable, "-c", "pass"], clock=lambda: now[0])
    second = next_gate.submit("manual")
    assert next_gate.wait(second["id"], timeout=5)["exit_code"] == 0
    reports = RunHistory(tmp_path / "db", tmp_path / "logs").query()["items"]
    assert [r["process"] for r in reports] == ["normal", "error"]
    assert reports[0]["outcome"] == "unknown"


def test_simultaneous_manual_and_scheduled_requests(tmp_path):
    start = Barrier(2)
    command = [sys.executable, "-c", "pass"]

    def submit(trigger):
        gate = ExecutionGate(tmp_path, command, clock=lambda: 1797123600)
        start.wait(timeout=5)
        return gate.submit(trigger)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, ["manual", "scheduled"]))
    accepted, rejected = sorted(results, key=lambda r: not r["ok"])
    assert accepted["ok"] and not rejected["ok"]
    assert rejected["reason"] in ("busy", "duplicate")
    assert ExecutionGate(tmp_path, command).wait(accepted["id"], timeout=5)["exit_code"] == 0
    assert RunHistory(tmp_path / "db", tmp_path / "logs").query()["total"] == 1


def test_manager_process_exits_while_child_is_running(tmp_path):
    """启动方真的退出后，重新打开的管理端仍能等待同一批次的结果。"""
    (tmp_path / "runner.py").write_text(
        """from pathlib import Path
import time
print('2026-12-13 08:23:15 - INFO - 开始处理用户: 虚构')
print('2026-12-13 08:23:16 - INFO - 开始执行任务: 签到任务')
for _ in range(300):
    if Path('resume').exists():
        break
    time.sleep(.02)
print('2026-12-13 08:23:17 - INFO - 任务[签到任务]执行完成: 测试')
raise SystemExit(7)
""",
        encoding="utf8",
    )
    launcher = """import json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from runtime.run_manager import ExecutionGate
result = ExecutionGate('.', [sys.executable, '-X', 'utf8', 'runner.py']).submit('scheduled')
Path('receipt').write_text(json.dumps(result))
os._exit(0)
"""
    root = Path(__file__).resolve().parents[1] / "QDjob_editor"
    subprocess.run(
        [sys.executable, "-B", "-c", launcher, str(root)],
        cwd=tmp_path,
        timeout=10,
        check=True,
    )
    receipt = json.loads((tmp_path / "receipt").read_text())
    assert receipt["ok"]
    gate = ExecutionGate(tmp_path, [sys.executable, "-c", "pass"])
    try:
        assert gate.status(receipt["id"])["state"] == "running"
        assert gate.submit("manual")["reason"] == "busy"
    finally:
        (tmp_path / "resume").touch()
    closed = gate.wait(receipt["id"], timeout=4)
    assert (closed["state"], closed["exit_code"]) == ("closed", 7)
    (summary,) = RunHistory(tmp_path / "summary.db", tmp_path / "logs").query()["items"]
    assert (summary["id"], summary["process"], summary["completed"]) == (
        receipt["id"],
        "error",
        1,
    )
    assert not (tmp_path / ".qdjob_run.json").exists()


def test_unconfirmed_run_from_prior_version_cannot_be_replaced(tmp_path):
    import sqlite3
    from contextlib import closing

    # 上一版管理端崩溃后只剩执行记录，模拟未写入退出码的旧库。
    with closing(sqlite3.connect(tmp_path / ".qdjob-execution.sqlite3")) as conn, conn:
        conn.execute(
            "CREATE TABLE executions (id TEXT PRIMARY KEY, minute INTEGER UNIQUE, state TEXT, exit_code INTEGER)"
        )
        conn.execute("INSERT INTO executions VALUES ('old', 1, 'running', NULL)")
    gate = ExecutionGate(tmp_path, [sys.executable, "-c", "pass"])
    assert gate.status()["state"] == "unknown"
    assert gate.wait("old", timeout=0)["state"] == "unknown"
    assert gate.submit("manual")["reason"] == "busy"
    assert not (tmp_path / "logs/manual_run.log").exists()


def test_failed_launch_has_no_phantom_report(tmp_path):
    gate = ExecutionGate(tmp_path, [str(tmp_path / "does-not-exist")])
    assert gate.submit("manual")["reason"] == "start_error"
    assert gate.status()["state"] == "start_error"
    assert RunHistory(tmp_path / "history.db", tmp_path / "logs").query()["total"] == 0


def test_lost_supervisor_keeps_a_live_runner_blocked(tmp_path):
    """只终止测试自己启动的监督进程，验证失去退出证据后的行为。"""
    import time

    from runtime import execution

    script = tmp_path / "child.py"
    script.write_text(
        """from pathlib import Path
import time
Path('active').touch()
for _ in range(500):
    if Path('stop').exists():
        break
    time.sleep(.02)
Path('done').touch()
""",
        encoding="utf8",
    )
    gate = ExecutionGate(tmp_path, [sys.executable, str(script)])
    with subprocess.Popen(
        [sys.executable, "-I", "-B", execution.__file__],
        cwd=tmp_path,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as supervisor:
        try:
            with supervisor.stdin:
                supervisor.stdin.write(
                    json.dumps([gate.command, "manual", None, None, None]).encode("ascii")
                )
            result = json.loads(supervisor.stdout.readline())
            assert result["ok"]
            for _ in range(150):
                if (tmp_path / "active").exists():
                    break
                time.sleep(0.02)
            assert (tmp_path / "active").exists()
            supervisor.terminate()
            supervisor.wait(5)
            assert gate.wait(result["id"], timeout=1)["state"] == "unknown"
            assert gate.submit("scheduled")["reason"] == "busy"
        finally:
            (tmp_path / "stop").touch()
    for _ in range(150):
        if (tmp_path / "done").exists():
            break
        time.sleep(0.02)
    assert (tmp_path / "done").exists()
    assert gate.status()["state"] == "unknown"
    assert gate.submit("manual")["reason"] == "busy"
