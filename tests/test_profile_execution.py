"""独立管理档案到模拟执行服务。只使用虚构设置。"""

import json

from core.web_config import default_tasks
from test_manage_web import authenticated_client
from webapp.web_editor import create_app


def manager(tmp_path, monkeypatch):
    shared = tmp_path / "switches"
    shared.mkdir(exist_ok=True, parents=True)
    monkeypatch.setenv("QDJOB_SIMULATION_DIR", str(shared))
    app = create_app(tmp_path / "manager", mode="manage", manage_password="独立管理口令-测试-123")
    client, csrf = authenticated_client(app)
    return client, csrf, shared / "tasks.json"


def test_manage_publishes_only_ordered_task_switches(tmp_path, monkeypatch):
    client, csrf, snapshot = manager(tmp_path, monkeypatch)
    assert json.loads(snapshot.read_bytes()) == {"simulation": True, "users": []}
    assert client.get("/api/manage/state").json["data"]["simulation_export"] is True
    for name in ("private-A", "private-B"):
        assert client.post("/api/manage/profiles", headers=csrf, json={
            "name": name, "note": "private-note", "version": {"version": "7.9.420", "versioncode": "1656"},
        }).status_code == 201
    assert client.put("/api/manage/profiles/private-A/tasks", headers=csrf,
                      json={"tasks": {"签到任务": False}}).status_code == 200
    expected = {"simulation": True, "users": [
        {"tasks": default_tasks() | {"签到任务": False}}, {"tasks": default_tasks()},
    ]}
    assert list(snapshot.parent.iterdir()) == [snapshot]
    assert json.loads(snapshot.read_bytes()) == expected
    backup = client.get("/api/manage/export").json
    assert client.delete("/api/manage/profiles/private-A", headers=csrf).status_code == 200
    assert json.loads(snapshot.read_bytes())["users"] == expected["users"][1:]
    assert client.delete("/api/manage/profiles/private-B", headers=csrf).status_code == 200
    assert json.loads(snapshot.read_bytes())["users"] == []
    restored, csrf, copy = manager(tmp_path / "restore", monkeypatch)
    assert restored.post("/api/manage/restore", headers=csrf, json=backup).status_code == 201
    assert json.loads(copy.read_bytes()) == expected
    copy.unlink()
    manager(tmp_path / "restore", monkeypatch)
    assert json.loads(copy.read_bytes()) == expected


def service_for(tmp_path, snapshot):
    from datetime import datetime

    from execution_service import ExecutionService
    from runtime.handover import ScheduleHandover
    from runtime.simulator import profile_gate

    plan = tmp_path / "plan"
    plan.mkdir(exist_ok=True)
    (plan / "crontab.txt").write_text("23 8 * * *", encoding="utf8")
    (plan / ".qdjob_schedule_disabled").touch()
    now = [datetime(2026, 12, 13, 8, 22).timestamp()]
    gate = profile_gate(tmp_path / "executor", snapshot.parent, clock=lambda: now[0])
    service = ExecutionService(ScheduleHandover(gate, plan, "23 8 * * *"), "simulation")
    return service, gate, now


def test_manual_and_scheduled_batches_pin_switches_before_receipt(tmp_path, monkeypatch):
    from runtime.run_history import RunHistory

    client, csrf, snapshot = manager(tmp_path, monkeypatch)
    for name, task in (("private-A", "签到任务"), ("private-B", "阅读时长上报")):
        assert client.post("/api/manage/profiles", headers=csrf, json={
            "name": name, "tasks": {task: False},
        }).status_code == 201
    service, gate, now = service_for(tmp_path, snapshot)
    assert service.handle("manual")["reason"] == "paused"
    assert service.handle("activate")["ok"]
    assert service.poll()["reason"] == "transition_minute"
    now[0] += 60
    first = service.poll()
    assert first["ok"]
    assert client.put("/api/manage/profiles/private-A/tasks", headers=csrf,
                      json={"tasks": {"签到任务": True}}).status_code == 200
    assert gate.wait(first["id"], 6)["exit_code"] == 0
    assert service.poll()["reason"] == "already_checked"
    assert service.handle("manual")["reason"] == "duplicate"
    now[0] += 24 * 3600
    second = service.handle("manual")
    assert second["ok"] and second["mode"] == "simulation"
    snapshot.unlink()
    assert gate.wait(second["id"], 6)["exit_code"] == 0
    history = RunHistory(tmp_path / "db", gate.log.parent)
    for _ in range(2):
        history.sync()
    page = RunHistory.readonly(tmp_path / "db").query()
    assert not page["warning"] and not page["previews"] and page["total"] == 2
    manual, scheduled = page["items"]
    for report, receipt, trigger, day, started, skipped in (
        (scheduled, first, "scheduled", "2026-12-13", 18, 2),
        (manual, second, "manual", "2026-12-14", 17, 1),
    ):
        assert report["simulation"] and report["simulation_date"] == day
        assert (report["id"], report["trigger"], report["exit_code"]) == (receipt["id"], trigger, 0)
        assert report["finished_at"] and report["outcome"] == "complete"
        assert (report["users"], report["started"], report["completed"], report["skipped"]) == (2, started, started, skipped)
        assert [(row["user"], row["task"]) for row in report["tasks"] if row["status"] == "skipped"] == (
            ([(1, "签到任务")] if trigger == "scheduled" else []) + [(2, "阅读时长上报")]
        )
    assert "private" not in gate.log.read_text(encoding="utf8") + str(page) + str(second)
    assert history.deliver(lambda _: 1 / 0) == {"sent": 0, "errors": 0}


def test_invalid_snapshots_never_start_or_expose_data(tmp_path, monkeypatch):
    import os

    _, _, snapshot = manager(tmp_path, monkeypatch)
    service, gate, now = service_for(tmp_path, snapshot)
    valid = {"tasks": default_tasks()}
    samples = [
        b"", b"{" + b"[" * 10000, b"\xff", b"[" * 1500,
        b'{"simulation":true,"users":[],"users":[]}',
        b'{"simulation":true,"users":[]}' + b" " * 65536,
        b'{"simulation":1,"users":[]}', b'{"simulation":true,"users":{}}',
        b'{"simulation":true,"date":"2026-12-13","users":[]}',
    ]
    for bad in ([valid] * 4, [valid, None], [{"tasks": {}}], [{"tasks": []}],
                [dict(valid, username="private")], [dict(valid, outcomes={})], [dict(valid, readtime=True)],
                [{"tasks": default_tasks() | {"签到任务": 1}}], [{"tasks": default_tasks() | {"private": True}}]):
        samples.append(json.dumps({"simulation": True, "users": bad}).encode())
    snapshot.unlink()
    for raw in [None, *samples]:
        if raw is not None:
            snapshot.write_bytes(raw)
        reply = service.handle("activate")
        assert reply["reason"] == "invalid_simulation" and "private" not in str(reply)
        assert service.status()["issues"] == ["invalid_simulation"]
    snapshot.unlink()
    other = tmp_path / "not-a-snapshot"
    other.write_bytes(b'{"simulation":true,"users":[]}')
    snapshot.symlink_to(other)
    assert service.handle("activate")["reason"] == "invalid_simulation"
    snapshot.unlink()
    os.mkfifo(snapshot)
    assert service.handle("activate")["reason"] == "invalid_simulation"
    snapshot.unlink()
    snapshot.write_bytes(other.read_bytes())
    assert service.handle("activate")["ok"]
    now[0] += 60
    snapshot.write_bytes(b"private corrupt")
    assert service.poll()["reason"] == "invalid_simulation"
    assert service.status()["state"] == "paused"
    assert service.handle("manual")["reason"] == "paused"
    assert gate.status()["state"] == "idle" and not gate.log.exists()
    snapshot.write_bytes(other.read_bytes())
    assert service.handle("activate")["ok"]
    now[0] += 60
    snapshot.unlink()
    assert service.handle("manual")["reason"] == "invalid_simulation"
    assert service.status()["state"] == "paused" and not gate.log.exists()


def test_snapshot_write_failure_keeps_the_last_confirmed_settings(tmp_path, monkeypatch):
    from core import profiles

    client, csrf, snapshot = manager(tmp_path, monkeypatch)
    assert client.post("/api/manage/profiles", headers=csrf, json={"name": "A"}).status_code == 201
    previous = snapshot.read_bytes()
    write = profiles.atomic_write_json

    def fail(path, data):
        if path == snapshot:
            raise OSError("private")
        write(path, data)

    monkeypatch.setattr(profiles, "atomic_write_json", fail)
    result = client.put("/api/manage/profiles/A/tasks", headers=csrf, json={"tasks": {"签到任务": False}})
    assert result.status_code == 500 and "private" not in result.json["message"]
    assert snapshot.read_bytes() == previous
    assert client.get("/api/manage/state").json["data"]["tasks"]["A"]["签到任务"] is True


def test_empty_snapshot_restarts_paused_and_lost_result_blocks_reactivation(tmp_path, monkeypatch):
    import sqlite3

    from runtime.run_history import RunHistory

    _, _, snapshot = manager(tmp_path, monkeypatch)
    service, gate, now = service_for(tmp_path, snapshot)
    assert service.handle("activate")["ok"]
    now[0] += 60
    receipt = service.handle("manual")
    assert gate.wait(receipt["id"], 6)["exit_code"] == 0
    report, = RunHistory(tmp_path / "db", gate.log.parent).query()["items"]
    assert report["simulation"] is True and report["outcome"] == "no_tasks" and report["users"] == 0
    service, gate, now = service_for(tmp_path, snapshot)
    assert service.status()["state"] == "paused" and service.status()["execution"]["id"] == receipt["id"]
    assert service.handle("manual")["reason"] == "paused"
    with sqlite3.connect(gate.db) as conn:
        conn.execute("INSERT INTO executions VALUES ('orphan', 1, 'running', NULL)")
    assert service.handle("activate")["reason"] == "unknown"
    assert service.status()["execution"]["state"] == "unknown"
    assert gate.log.read_text(encoding="utf8").count("批次结束") == 1


def test_simulated_process_failure_before_first_message_cannot_create_a_notice(tmp_path, monkeypatch):
    import sys

    from runtime.run_history import RunHistory

    _, _, snapshot = manager(tmp_path, monkeypatch)
    service, gate, now = service_for(tmp_path, snapshot)
    # 模拟子进程尚未输出任何一行就退出，监督进程仍应保留模拟标记。
    gate.command = [sys.executable, "-I", "-c", "raise SystemExit(7)"]
    assert service.handle("activate")["ok"]
    now[0] += 60
    receipt = service.handle("manual")
    assert receipt["ok"] and gate.wait(receipt["id"], 6)["exit_code"] == 7
    history = RunHistory(tmp_path / "db", gate.log.parent)
    page = history.query()
    report, = page["items"]
    assert report.get("simulation") is True and report["process"] == "error" and report["exit_code"] == 7
    assert not page["previews"] and history.deliver(lambda _: 1 / 0) == {"sent": 0, "errors": 0}
    # 同一编号的旧格式副本缺少标记，也不能把历史改成真实任务。
    gate.log.write_text(gate.log.read_text(encoding="utf8").replace("执行 模拟 run=", "执行 run="), encoding="utf8")
    assert not history.query()["previews"]


def test_snapshot_directory_is_dedicated_and_corrupt_source_withdraws_switches(tmp_path, monkeypatch):
    import pytest

    from core.profiles import ProfileStore

    directory = tmp_path / "manager"
    (directory / "inside").mkdir(parents=True)
    for bad in (directory, directory.parent, directory / "inside", tmp_path / "missing"):
        with pytest.raises(ValueError):
            ProfileStore(directory, simulation_dir=bad)
    mixed = tmp_path / "mixed"
    mixed.mkdir()
    (mixed / "unrelated.json").touch()
    with pytest.raises(ValueError):
        ProfileStore(directory, simulation_dir=mixed)
    assert not (mixed / "tasks.json").exists()
    client, csrf, snapshot = manager(tmp_path, monkeypatch)
    assert client.post("/api/manage/profiles", headers=csrf, json={"name": "A"}).status_code == 201
    assert snapshot.exists()
    (directory / "profiles.json").write_bytes(b"invalid")
    with pytest.raises(ValueError):
        manager(tmp_path, monkeypatch)
    assert not snapshot.exists()


def test_three_disabled_profiles_are_not_confused_with_empty_input(tmp_path, monkeypatch):
    from runtime.run_history import RunHistory

    client, csrf, snapshot = manager(tmp_path, monkeypatch)
    disabled = dict.fromkeys(default_tasks(), False)
    for name in ("A", "B", "C"):
        assert client.post("/api/manage/profiles", headers=csrf, json={"name": name, "tasks": disabled}).status_code == 201
    service, gate, now = service_for(tmp_path, snapshot)
    assert service.handle("activate")["ok"]
    now[0] += 60
    run = service.poll()
    assert run["ok"] and gate.wait(run["id"], 6)["exit_code"] == 0
    report, = RunHistory(tmp_path / "db", gate.log.parent).query()["items"]
    assert (report["users"], report["outcome"], report["started"], report["skipped"]) == (3, "no_tasks", 0, 30)
    for user in (1, 2, 3):
        assert {row["task"] for row in report["tasks"] if row["user"] == user} == disabled.keys()
