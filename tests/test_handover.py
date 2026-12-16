"""真实临时目录和模拟子进程，验证调度交接与回滚。"""

import sys
from datetime import datetime

from runtime.run_manager import ExecutionGate


def test_guarded_switch_and_rollback(tmp_path):
    from runtime.handover import ScheduleHandover

    legacy = tmp_path / "old"
    legacy.mkdir()
    schedule = legacy / "crontab.txt"
    schedule.write_text("23 8 * * *\n")
    disabled = legacy / ".qdjob_schedule_disabled"
    now = [datetime(2026, 12, 13, 8, 22).timestamp()]
    new = tmp_path / "new"
    command = [sys.executable, "-c", "pass"]
    gate = ExecutionGate(new, command, clock=lambda: now[0])
    control = ScheduleHandover(gate, legacy, "23 8 * * *")
    assert control.activate()["reason"] == "legacy_enabled"
    assert gate.submit("manual")["reason"] == "paused"
    disabled.write_text("disabled\n")
    marker = legacy / ".qdjob_run.json"
    marker.write_text("{}")
    assert control.activate()["reason"] == "legacy_busy"
    marker.unlink()
    assert control.activate()["ok"]
    assert control.submit("manual")["reason"] == "transition_minute"
    now[0] += 60
    result = control.submit("scheduled")
    assert result["ok"]
    assert gate.wait(result["id"], timeout=5)["exit_code"] == 0
    assert control.submit("manual")["reason"] == "duplicate"
    assert not control.pause()["safe_to_resume"]
    now[0] += 60
    assert control.pause()["safe_to_resume"]
    assert control.submit("scheduled")["reason"] == "paused"
    restarted = ExecutionGate(new, command, clock=lambda: now[0])
    assert restarted.submit("manual")["reason"] == "paused"
    assert schedule.read_text() == "23 8 * * *\n" and disabled.exists()


def test_inflight_rollback_blocks_reactivation_and_obsolete_submissions(tmp_path):
    from runtime.handover import ScheduleHandover

    old = tmp_path / "old"
    old.mkdir()
    schedule = old / "crontab.txt"
    schedule.write_text("23 8 * * *")
    disabled = old / ".qdjob_schedule_disabled"
    disabled.touch()
    clock = [datetime(2026, 12, 13, 8, 22).timestamp()]
    new = tmp_path / "new"
    runner = "from pathlib import Path\nimport time\nfor _ in range(300):\n if Path('end').exists(): break\n time.sleep(.02)"
    gate = ExecutionGate(new, [sys.executable, "-c", runner], clock=lambda: clock[0])
    first = ScheduleHandover(gate, old, "23 8 * * *")
    second = ScheduleHandover(gate, old, "23 8 * * *")
    assert first.activate()["ok"]
    assert second.activate()["reason"] == "owned"
    clock[0] += 60
    task = first.submit("scheduled")
    try:
        clock[0] += 60
        assert second.pause()["issues"] == ["busy"]
        assert second.activate()["reason"] == "busy"
    finally:
        (new / "end").touch()
    assert gate.wait(task["id"], 5)["state"] == "closed"
    assert second.pause()["safe_to_resume"]
    assert second.activate()["ok"]
    clock[0] += 60
    assert first.submit("manual")["reason"] == "paused"
    assert second.submit("scheduled")["reason"] == "not_due"
    disabled.unlink()
    assert second.submit("manual")["reason"] == "legacy_enabled"
    disabled.touch()
    assert second.submit("manual")["reason"] == "paused"
    assert second.activate()["ok"]
    clock[0] += 60
    schedule.write_text("25 8 * * *")
    assert second.submit("manual")["reason"] == "changed"
    assert not second.pause()["safe_to_resume"]


def test_handover_cannot_release_legacy_in_the_minute_it_claimed(tmp_path):
    from runtime.handover import ScheduleHandover

    old = tmp_path / "old"
    old.mkdir()
    (old / "crontab.txt").write_text("23 8 * * *")
    (old / ".qdjob_schedule_disabled").touch()
    gate = ExecutionGate(tmp_path / "new", [sys.executable, "-c", "pass"], clock=lambda: 1800)
    handover = ScheduleHandover(gate, old, "23 8 * * *")
    assert handover.activate()["ok"]
    assert not handover.pause()["safe_to_resume"]


def test_activation_returns_busy_while_backup_holds_execution_lock(tmp_path):
    from runtime.handover import ScheduleHandover
    from runtime.local_files import process_lock

    old = tmp_path / "old"
    old.mkdir()
    (old / "crontab.txt").write_text("23 8 * * *")
    (old / ".qdjob_schedule_disabled").touch()
    gate = ExecutionGate(tmp_path / "new", [sys.executable, "-c", "pass"], clock=lambda: 1800)
    handover = ScheduleHandover(gate, old, "23 8 * * *")

    with process_lock(gate.workdir / ".qdjob-execution.lock") as acquired:
        assert acquired
        assert handover.activate()["reason"] == "busy"
    assert handover.activate()["ok"]


def test_read_only_check_compares_log_replay_and_reports(tmp_path):
    import json

    from check_handover import inspect_handover
    from runtime.run_history import RunHistory
    from test_run_history import MANUAL, PROOF, SCHEDULED

    old = tmp_path / "legacy"
    logs = old / "logs"
    logs.mkdir(parents=True)
    (old / "crontab.txt").write_text("23 8 * * *")
    (old / "config.json").write_text("do-not-read")
    (logs / "manual_run.log").write_text(SCHEDULED + MANUAL, encoding="utf8")
    (logs / "webui.log").write_text(PROOF, encoding="utf8")
    db = tmp_path / "summary.db"
    RunHistory(db, logs).sync()
    initial = {file: file.read_bytes() for file in tmp_path.rglob("*") if file.is_file()}
    check = inspect_handover(old, db, "23 8 * * *")
    assert check["issues"] == ["legacy_enabled", "latest_unknown"]
    assert check["matched"] == 2 and check["missing_end"] == 1
    assert check["latest"]["scheduled"]["completed"] == 1
    assert "仅用于脱敏测试" not in json.dumps(check, ensure_ascii=False)
    assert initial == {file: file.read_bytes() for file in tmp_path.rglob("*") if file.is_file()}
    (logs / "manual_run.log").write_text(
        SCHEDULED + MANUAL.replace("09:46:59", "10:46:59"), encoding="utf8"
    )
    assert "history_mismatch" in inspect_handover(old, db, "23 8 * * *")["issues"]


def test_isolated_rehearsal_recovers_original_schedule_and_config(tmp_path):
    from check_handover import rehearse

    outcome = rehearse()
    assert outcome["restored"] and outcome["same_minute_blocked"]
    assert outcome["missed_minute_skipped"]
    assert outcome["mode"] == "simulation"
    assert outcome["scheduled"]["completed"] == 1
    assert outcome["scheduled"]["attention"] == 1
    assert outcome["manual"]["exit_code"] == 0
    assert outcome["batches"] == 2


def test_unknown_schedule_and_absent_database_stay_read_only(tmp_path, capsys):
    from check_handover import main
    from runtime.handover import inspect_source

    old = tmp_path / "legacy"
    old.mkdir()
    db = tmp_path / "missing.db"
    for expression in (
        "",
        "23 8 * * *\n1 10 * * *",
        "60 25 * * *",
        "*/0 * * * *",
        "非计划文本",
    ):
        (old / "crontab.txt").write_text(expression, encoding="utf8")
        data = inspect_source(old, "23 8 * * *")
        assert data == {"expression": None, "issues": ["source_error"]}
    args = [
        "inspect",
        "--legacy-dir",
        str(old),
        "--report-db",
        str(db),
        "--expected-cron",
        "23 8 * * *",
    ]
    assert main(args) == 1
    assert not db.exists()
    assert "非计划文本" not in capsys.readouterr().err


def test_cli_returns_attention_until_latest_run_confirmed(tmp_path, capsys):
    import json

    from check_handover import main
    from runtime.run_history import RunHistory
    from test_run_history import PROOF, SCHEDULED

    old = tmp_path / "legacy"
    logs = old / "logs"
    logs.mkdir(parents=True)
    db = tmp_path / "summary.db"
    (old / "crontab.txt").write_text("23 8 * * *")
    (old / ".qdjob_schedule_disabled").touch()
    (logs / "manual_run.log").write_text(SCHEDULED, encoding="utf8")
    history = RunHistory(db, logs)
    history.sync()
    args = [
        "inspect",
        "--legacy-dir",
        str(old),
        "--report-db",
        str(db),
        "--expected-cron",
        "23 8 * * *",
    ]
    assert main(args) == 2
    assert json.loads(capsys.readouterr().out)["issues"] == ["latest_unknown"]
    (logs / "webui.log").write_text(PROOF, encoding="utf8")
    history.sync()
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["matched"] == 1


def test_replay_checks_schedule_gaps_and_manual_collisions(tmp_path):
    from check_handover import inspect_handover
    from runtime.run_history import RunHistory
    from test_run_history import MANUAL, SCHEDULED

    old = tmp_path / "old"
    logs = old / "logs"
    logs.mkdir(parents=True)
    (old / "crontab.txt").write_text("23 8 * * *")
    (logs / "manual_run.log").write_text(
        SCHEDULED.replace("12-13", "12-11") + MANUAL.replace("09:46:", "08:23:") + SCHEDULED,
        encoding="utf8",
    )
    db = tmp_path / "db"
    RunHistory(db, logs).sync()
    result = inspect_handover(old, db, "23 8 * * *")
    assert result["schedule"]["expected"] == 3
    assert result["schedule"]["matched"] == 2
    assert result["schedule"]["manual_at_due"] == 1
    assert result["schedule"]["missing"] == 1
    assert result["schedule"]["same_minute"] == 1
    assert "schedule_difference" in result["issues"]


def test_schedule_polls_only_the_current_minute_without_catchup(tmp_path):
    from runtime.handover import ScheduleHandover
    from runtime.run_history import RunHistory

    old = tmp_path / "old"
    old.mkdir()
    (old / "crontab.txt").write_text("23 8 * * *")
    (old / ".qdjob_schedule_disabled").touch()
    now = [datetime(2026, 12, 13, 8, 21).timestamp()]
    new = tmp_path / "candidate"
    gate = ExecutionGate(new, [sys.executable, "-c", "pass"], clock=lambda: now[0])
    control = ScheduleHandover(gate, old, "23 8 * * *")
    assert control.tick()["reason"] == "paused"
    assert control.activate()["ok"]
    assert control.tick()["reason"] == "transition_minute"
    now[0] += 60
    assert control.tick()["reason"] == "not_due"
    now[0] += 120  # 从 08:22 跳到 08:24，错过的分钟不补跑。
    assert control.tick()["reason"] == "not_due"
    now[0] -= 60  # 时钟回退后也不能补跑。
    assert control.tick()["reason"] == "already_checked"
    now[0] = datetime(2026, 12, 14, 8, 23, 11).timestamp()
    receipt = control.tick()
    assert receipt["ok"] and gate.wait(receipt["id"], 5)["exit_code"] == 0
    now[0] += 20
    assert control.tick()["reason"] == "already_checked"
    (report,) = RunHistory(new / "db", new / "logs").query()["items"]
    assert (report["trigger"], report["started_at"]) == ("scheduled", "2026-12-14 08:23:11")


def test_schedule_cannot_shift_to_another_due_minute_during_launch(tmp_path):
    from runtime.handover import ScheduleHandover
    from runtime.run_history import RunHistory

    old = tmp_path / "old"
    old.mkdir()
    (old / "crontab.txt").write_text("* * * * *")
    (old / ".qdjob_schedule_disabled").touch()
    new = tmp_path / "candidate"
    t = datetime(2026, 12, 13, 8, 22).timestamp()
    # 激活、轮询和启动时，模拟时间恰好从 08:23:59 跨到下一个同样命中计划的分钟。
    readings = iter([t, t + 119, t + 120])
    gate = ExecutionGate(new, [sys.executable, "-c", "pass"], clock=lambda: next(readings, t + 120))
    control = ScheduleHandover(gate, old, "* * * * *")
    assert control.activate()["ok"]
    stale = control.tick()
    if stale["ok"]:
        gate.wait(stale["id"], 5)
    assert stale.get("reason") == "expired"
    assert gate.status()["state"] == "idle"
    current = control.tick()
    assert current["ok"] and gate.wait(current["id"], 5)["exit_code"] == 0
    (report,) = RunHistory(new / "db", new / "logs").query()["items"]
    assert report["started_at"] == "2026-12-13 08:24:00"


def test_busy_schedule_is_not_retried_after_manual_work_finishes(tmp_path):
    from runtime.handover import ScheduleHandover
    from runtime.run_history import RunHistory

    old = tmp_path / "old"
    old.mkdir()
    (old / "crontab.txt").write_text("23 8 * * *")
    (old / ".qdjob_schedule_disabled").touch()
    now = [datetime(2026, 12, 13, 8, 21).timestamp()]
    new = tmp_path / "new"
    runner = "from pathlib import Path\nimport time\nfor _ in range(300):\n if Path('stop').exists(): break\n time.sleep(.02)"
    gate = ExecutionGate(new, [sys.executable, "-c", runner], clock=lambda: now[0])
    control = ScheduleHandover(gate, old, "23 8 * * *")
    assert control.activate()["ok"]
    now[0] += 60
    manual = control.submit("manual")
    try:
        assert manual["ok"]
        now[0] += 60
        assert control.tick()["reason"] == "busy"
    finally:
        (new / "stop").touch()
    assert gate.wait(manual["id"], 5)["exit_code"] == 0
    now[0] += 20
    assert control.tick()["reason"] == "already_checked"
    now[0] += 40
    assert control.tick()["reason"] == "not_due"
    (report,) = RunHistory(new / "db", new / "logs").query()["items"]
    assert report["trigger"] == "manual"


def test_handover_identifies_only_backward_signin_label_differences(tmp_path):
    from check_handover import inspect_handover
    from runtime.run_history import RunHistory
    from test_run_history import PROOF, SCHEDULED

    logs = tmp_path / "logs"
    logs.mkdir()
    (tmp_path / "crontab.txt").write_text("23 8 * * *")
    (logs / "webui.log").write_text(PROOF, encoding="utf8")
    log = logs / "manual_run.log"
    log.write_text(SCHEDULED, encoding="utf8")
    db = tmp_path / "old.db"
    RunHistory(db, logs).sync()
    before = db.read_bytes()
    current = SCHEDULED.replace("执行完成: 仅用于脱敏测试", "执行完成: 今日已签到")
    log.write_text(current, encoding="utf8")
    check = inspect_handover(tmp_path, db, "23 8 * * *")
    assert check["matched"] == 0 and check["signin_refined"] == 1
    assert "history_mismatch" in check["issues"]
    assert db.read_bytes() == before

    # 退出码改变不能归入文案差异。
    (logs / "webui.log").write_text(PROOF.replace("退出码 0", "退出码 1"), encoding="utf8")
    check = inspect_handover(tmp_path, db, "23 8 * * *")
    assert check["signin_refined"] == 0 and "history_mismatch" in check["issues"]
    (logs / "webui.log").write_text(PROOF, encoding="utf8")
    RunHistory(db, logs).sync()
    check = inspect_handover(tmp_path, db, "23 8 * * *")
    assert check["matched"] == 1 and check["signin_refined"] == 0
    log.write_text(current.replace("今日已签到", "签到成功"), encoding="utf8")
    check = inspect_handover(tmp_path, db, "23 8 * * *")
    assert check["signin_refined"] == 0 and "history_mismatch" in check["issues"]


def test_business_refinement_does_not_relax_handover_comparison(tmp_path):
    from check_handover import inspect_handover
    from runtime.run_history import RunHistory
    from test_run_history import PROOF, SCHEDULED

    logs = tmp_path / "logs"
    logs.mkdir()
    (tmp_path / "crontab.txt").write_text("23 8 * * *")
    (logs / "webui.log").write_text(PROOF, encoding="utf8")
    log = logs / "manual_run.log"
    db = tmp_path / "old.db"
    old = SCHEDULED + SCHEDULED.split("\n", 1)[1].replace("签到任务", "广告加点任务")
    log.write_text(old, encoding="utf8")
    RunHistory(db, logs).sync()
    before = db.read_bytes()
    current = old.replace("执行完成: 仅用于脱敏测试", "执行完成: 今日已签到", 1).replace(
        "执行完成: 仅用于脱敏测试", "执行完成: 已完成可执行子任务，剩余2个需阅读解锁")
    log.write_text(current, encoding="utf8")
    check = inspect_handover(tmp_path, db, "23 8 * * *")
    assert (check["matched"], check["signin_refined"], check["business_refined"]) == (0, 0, 1)
    assert "history_mismatch" in check["issues"] and before == db.read_bytes()
    RunHistory(db, logs).sync()
    check = inspect_handover(tmp_path, db, "23 8 * * *")
    assert check["matched"] == 1 and check["business_refined"] == 0
    log.write_text(current.replace("剩余2个", "剩余3个"), encoding="utf8")
    check = inspect_handover(tmp_path, db, "23 8 * * *")
    assert "history_mismatch" in check["issues"] and check["business_refined"] == 0
