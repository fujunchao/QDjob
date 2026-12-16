"""候选执行服务的进程生命周期。所有工作目录、时钟和任务都与现网隔离。"""

import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import datetime
from pathlib import Path

import pytest
from execution_service import ExecutionService
from runtime import service_control
from runtime.execution import ExecutionGate
from runtime.handover import ScheduleHandover
from runtime.service_control import LOCK, controller, dispatch, request

ENTRY = Path(__file__).resolve().parents[1] / "QDjob_editor" / "execution_service.py"
PLAN = "23 8 * * *"


@pytest.fixture
def paths(tmp_path):
    old = tmp_path / "legacy"
    old.mkdir()
    (old / "crontab.txt").write_text(PLAN, encoding="utf8")
    return old, tmp_path / "candidate"


def _args(work, action, *options):
    return [sys.executable, "-B", "-X", "utf8", str(ENTRY), action, "--workdir", str(work), *options]


def _request(work, action, expected=0):
    result = subprocess.run(_args(work, action), check=False, capture_output=True, timeout=12)
    assert result.returncode == expected, (result.stdout, result.stderr)
    return json.loads(result.stdout)


@contextmanager
def _serve(old, work):
    args = _args(work, "serve", "--legacy-dir", str(old), "--expected-cron", PLAN, "--simulate")
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            for _ in range(100):
                if proc.poll() is not None:
                    pytest.fail(f"服务意外退出 {proc.communicate()}")
                if request(work, "status").get("ok"):
                    break
                time.sleep(0.05)
            else:
                pytest.fail("服务未就绪")
            yield proc
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=8)


def test_cli_starts_paused_and_requires_explicit_activation_after_restart(paths):
    old, work = paths
    assert _request(work, "status", 2)["reason"] == "offline"
    assert not work.exists()
    with _serve(old, work) as proc:
        info = _request(work, "status")
        assert info["mode"] == "simulation" and info["state"] == "paused"
        assert info["issues"] == ["legacy_enabled"]
        assert _request(work, "activate", 2)["reason"] == "legacy_enabled"
        (old / ".qdjob_schedule_disabled").touch()
        assert _request(work, "activate")["ok"]
        assert _request(work, "status")["state"] == "active"
        assert _request(work, "stop")["ok"]
        assert proc.wait(timeout=6) == 0
    assert _request(work, "status", 2)["reason"] == "offline"
    with _serve(old, work) as proc:
        assert _request(work, "status")["state"] == "paused"
        assert _request(work, "manual", 2)["reason"] == "paused"
        assert _request(work, "stop")["ok"]
        assert proc.wait(timeout=6) == 0
    assert not (work / "logs/manual_run.log").exists()
    assert (old / "crontab.txt").read_text() == PLAN


def test_read_only_web_tracks_simulator_without_access_to_workdir(paths, tmp_path, monkeypatch):
    from test_report_web import login
    from webapp.web_editor import create_app

    old, work = paths
    public = tmp_path / "status"
    public.mkdir()
    monkeypatch.setenv("QDJOB_STATUS_DIR", str(public))
    web = create_app(workdir=tmp_path / "web", password="test-only").test_client()
    url = "/api/execution-status"
    assert web.get(url).status_code == 401
    headers = login(web)
    assert 'id="execution"' in web.get("/run").text
    assert web.get(url).json["data"] == {"availability": "unavailable"}
    with _serve(old, work) as proc:
        reply = web.get(url)
        assert reply.json["data"] == {
            "availability": "fresh", "mode": "simulation", "state": "paused",
            "batch": "idle", "exit_code": None,
        }
        assert "no-store" in reply.headers["Cache-Control"]
        assert web.post(url, headers=headers, json={"action": "activate"}).status_code == 405
        assert _request(work, "status")["state"] == "paused"
        assert [p.name for p in public.iterdir()] == ["execution.json"]
        assert _request(work, "stop")["ok"]
        assert proc.wait(timeout=6) == 0
    assert web.get(url).json["data"] == {"availability": "unavailable"}
    assert web.get("/api/runs").json["data"]["total"] == 0


def test_restart_after_kill_and_rejected_second_instance(paths):
    old, work = paths
    (old / ".qdjob_schedule_disabled").touch()
    with _serve(old, work) as proc:
        assert request(work, "activate")["ok"]
        result = subprocess.run(
            _args(work, "serve", "--legacy-dir", str(old), "--expected-cron", PLAN, "--simulate"),
            check=False,
            capture_output=True,
            timeout=5,
        )
        assert result.returncode == 2 and json.loads(result.stdout)["reason"] == "already_running"
        assert request(work, "status")["state"] == "active"
        proc.kill()
        proc.wait(5)
    assert _request(work, "health", 2)["reason"] == "offline"
    with _serve(old, work):
        assert _request(work, "health")["ok"]
        assert request(work, "status")["state"] == "paused"
        assert request(work, "manual")["reason"] == "paused"


def _service(paths, program="pass"):
    old, work = paths
    (old / ".qdjob_schedule_disabled").touch()
    now = [datetime(2026, 12, 13, 8, 22).timestamp()]
    gate = ExecutionGate(work, [sys.executable, "-c", program], clock=lambda: now[0])
    service = ExecutionService(ScheduleHandover(gate, old, PLAN), "simulation")
    assert service.handle("activate")["ok"]
    assert service.poll()["reason"] == "transition_minute"
    now[0] += 60
    return service, gate


def test_service_runs_once_and_blocks_manual_in_same_minute(paths):
    service, gate = _service(paths)
    run = service.poll()
    assert run["ok"] and gate.wait(run["id"], 5)["exit_code"] == 0
    assert service.poll()["reason"] == "already_checked"
    assert service.handle("manual")["reason"] == "duplicate"
    assert service.status()["state"] == "active"
    assert gate.log.read_text(encoding="utf8").count("定时 执行") == 1


@pytest.mark.parametrize("reason", ["legacy_enabled", "changed", "source_error"])
def test_unsafe_source_revokes_service_activation(paths, reason):
    service, gate = _service(paths)
    old, _ = paths
    if reason == "legacy_enabled":
        (old / ".qdjob_schedule_disabled").unlink()
    elif reason == "changed":
        (old / "crontab.txt").write_text("35 9 * * *")
    else:
        (old / "crontab.txt").unlink()
    assert service.poll()["reason"] == reason
    assert service.status()["state"] == "paused"
    assert service.status()["issues"] == [reason]
    assert service.handle("manual")["reason"] == "paused"
    assert not gate.log.exists()


def test_unknown_execution_pauses_service_until_manually_reviewed(paths):
    service, gate = _service(paths)
    # 上次进程被强制中断，只有数据库中的在途记录，没有持锁的监督进程。
    with sqlite3.connect(gate.db) as conn:
        conn.execute("INSERT INTO executions VALUES ('orphan', 1, 'running', NULL)")
    assert service.poll()["reason"] == "unknown"
    info = service.status()
    assert info["state"] == "paused" and info["execution"]["state"] == "unknown"
    assert "unknown" in info["issues"]
    assert service.handle("activate")["reason"] == "unknown"
    assert service.handle("manual")["reason"] == "paused"
    assert not service.handle("pause")["safe_to_resume"]
    assert not gate.log.exists()


def test_pause_and_stop_wait_for_inflight_task(paths):
    _, work = paths
    service, gate = _service(
        paths,
        """from pathlib import Path
import time
for _ in range(500):
    if Path("release").exists(): break
    time.sleep(.02)
raise SystemExit(7)
""",
    )
    run = service.handle("manual")
    assert run["ok"]
    assert run["mode"] == "simulation" and "模拟" in run["message"]

    ready = threading.Event()
    stop = threading.Event()

    def run_loop():
        with controller(work) as channel:
            ready.set()
            return service.run(channel, stop)

    with ThreadPoolExecutor(max_workers=1) as pool:
        loop = pool.submit(run_loop)
        try:
            assert ready.wait(5)
            assert "busy" in request(work, "pause")["issues"]
            assert request(work, "manual")["reason"] == "paused"
            assert request(work, "stop")["ok"]
            assert request(work, "status")["state"] == "draining"
            assert request(work, "activate")["reason"] == "draining"
            assert not loop.done()
        finally:
            stop.set()
            (work / "release").touch()
        assert loop.result(timeout=5) == 0
    assert gate.status(run["id"])["exit_code"] == 7


def test_control_slot_expires_without_replay_and_health_is_independent(tmp_path):
    received = []
    with controller(tmp_path) as conn:
        assert request(tmp_path, "manual", timeout=0.05)["reason"] == "unknown"
        dispatch(conn, received.append)
        assert received == []
        with conn:
            conn.execute("UPDATE control SET expires=?", (time.monotonic() + 60,))
        assert request(tmp_path, "activate")["reason"] == "occupied"
        assert _request(tmp_path, "health")["ok"]
        past = time.time() - 90
        os.utime(tmp_path / LOCK, (past, past))
        assert _request(tmp_path, "health", 2)["reason"] == "stale"
        assert conn.execute("SELECT action,reply FROM control").fetchone() == ("manual", None)
    with controller(tmp_path) as conn:
        dispatch(conn, received.append)
        assert not received
        assert not conn.execute("SELECT 1 FROM control").fetchone()


def test_late_activation_cannot_cross_instance_restart(tmp_path, monkeypatch):
    original_health = service_control.health
    with ExitStack() as services:
        services.enter_context(controller(tmp_path))

        def restart_after_check(workdir):
            check = original_health(workdir)
            assert check["ok"]
            services.close()
            services.enter_context(controller(workdir))
            return check

        monkeypatch.setattr(service_control, "health", restart_after_check)
        result = request(tmp_path, "activate", timeout=0.5)
        assert result["reason"] == "restarted"
        with sqlite3.connect(tmp_path / service_control.DB) as db:
            assert not db.execute("SELECT 1 FROM control").fetchone()


def test_concurrent_requests_cannot_replace_pending_action(tmp_path):
    received = []

    def handle(action):
        received.append(action)
        return {"ok": True}

    with controller(tmp_path) as conn, ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(request, tmp_path, "pause", 5)
        deadline = time.monotonic() + 3
        while not conn.execute("SELECT 1 FROM control").fetchone():
            assert time.monotonic() < deadline
            time.sleep(0.01)
        second = pool.submit(request, tmp_path, "activate", 2)
        assert second.result(timeout=3)["reason"] == "occupied"
        assert service_control.health(tmp_path)["ok"]
        dispatch(conn, handle)
        assert first.result(timeout=3)["ok"] and received == ["pause"]
