"""以真实文件格式回放，所有输入均为虚构数据。"""

import os

import pytest
from runtime.run_history import RunHistory

SCHEDULED = """===== [2026-12-13 08:23:14] 定时 执行 =====
2026-12-13 08:23:15,821 - Qidian - INFO - 开始处理用户: 仅用于脱敏测试
2026-12-13 08:23:20,500 - Qidian - INFO - 开始执行任务: 签到任务
2026-12-13 08:23:21,100 - Qidian - INFO - 任务[签到任务]执行完成: 仅用于脱敏测试
"""
PROOF = """2026-12-13 08:23:14 - INFO - 定时任务触发：cron=23 8 * * *
2026-12-13 08:37:52 - INFO - 定时任务完成：退出码 0
"""
MANUAL = """===== [2026-12-13 09:46:59] 手动执行: demo =====
2026-12-13 09:47:05 - INFO - 开始处理用户: 仅用于脱敏测试
2026-12-13 09:47:10 - INFO - 开始执行任务: 每日抽奖任务
2026-12-13 09:47:12 - WARNING - 任务[每日抽奖任务]因验证码中断: 仅用于脱敏测试
"""


def test_two_batches_with_independent_evidence(tmp_path):
    logs = tmp_path / "source"
    logs.mkdir()
    (logs / "manual_run.log").write_text(SCHEDULED + MANUAL, encoding="utf8")
    (logs / "webui.log").write_text(PROOF, encoding="utf8")
    (logs / "login.log").write_text(SCHEDULED, encoding="utf8")
    history = RunHistory(tmp_path / "history.sqlite3", logs)
    manual, scheduled = history.query()["items"]
    assert (scheduled["outcome"], scheduled["process"], scheduled["completed"]) == ("complete", "normal", 1)
    assert (manual["trigger"], manual["outcome"], manual["attention"]) == ("manual", "unknown", 1)
    assert scheduled["finished_at"] == "2026-12-13 08:37:52"
    assert "仅用于脱敏测试" not in str(history.query())
    assert "仅用于脱敏测试".encode() not in (tmp_path / "history.sqlite3").read_bytes()


def test_reload_rotation_and_partial_line(tmp_path):
    logs = tmp_path / "source"
    logs.mkdir()
    db = tmp_path / "history.sqlite3"
    active = logs / "manual_run.log"
    active.write_text(SCHEDULED.rstrip(), encoding="utf8")
    h = RunHistory(db, logs)
    assert h.query()["items"][0]["unresolved"] == 1
    active.write_text(SCHEDULED, encoding="utf8")
    (logs / "webui.log").write_text(PROOF, encoding="utf8")
    assert h.query()["items"][0]["outcome"] == "complete"
    active.rename(logs / "manual_run.log.1")
    active.write_text(MANUAL, encoding="utf8")
    restarted = RunHistory(db, logs)
    assert len(restarted.query()["items"]) == 2
    (logs / "webui.log").write_text("", encoding="utf8")
    active.write_text(MANUAL.split("开始处理用户")[0], encoding="utf8")
    manual, scheduled = restarted.query()["items"]
    assert (manual["attention"], scheduled["exit_code"]) == (1, 0)
    assert (logs / "manual_run.log.1").read_text(encoding="utf8") == SCHEDULED


def test_overlapping_and_ambiguous_proofs(tmp_path):
    (tmp_path / "manual_run.log").write_text(SCHEDULED + SCHEDULED, encoding="utf8")
    (tmp_path / "webui.log").write_text(PROOF, encoding="utf8")
    report = RunHistory(tmp_path / "db", tmp_path).query()["items"][0]
    assert report["outcome"] == "unknown"
    assert "记录冲突" in report["issues"]


def test_filters_pagination_and_deduplicated_notifications(tmp_path):
    log = tmp_path / "manual_run.log"
    log.write_text(SCHEDULED + MANUAL, encoding="utf8")
    (tmp_path / "webui.log").write_text(PROOF, encoding="utf8")
    h = RunHistory(tmp_path / "db", tmp_path)
    page = h.query(day="2026-12-13", limit=1)
    assert page["total"] == 2 and len(page["items"]) == 1
    assert h.query(page=2, limit=1)["items"][0]["trigger"] == "scheduled"
    assert h.query(trigger="manual", outcome="complete")["total"] == 0
    assert h.query(day="2026-12-14")["items"] == []
    messages = []
    assert len(h.previews()) == 1 and "等待验证" in h.previews()[0]["text"]
    assert h.deliver(messages.append) == {"sent": 1, "errors": 0}
    assert RunHistory(tmp_path / "db", tmp_path).deliver(messages.append)["sent"] == 0
    assert len(messages) == 1
    assert "仅用于脱敏测试" not in str(messages)


def test_failed_notice_does_not_change_results(tmp_path):
    (tmp_path / "manual_run.log").write_text(MANUAL, encoding="utf8")
    history = RunHistory(tmp_path / "db", tmp_path)
    before = history.query()

    def unavailable(event):
        raise OSError("模拟发送失败")

    assert history.deliver(unavailable) == {"sent": 0, "errors": 1}
    assert history.query() == before
    assert history.deliver(unavailable) == {"sent": 0, "errors": 0}


def test_truncated_ending_never_uses_another_runs_exit(tmp_path):
    (tmp_path / "manual_run.log").write_text(SCHEDULED, encoding="utf8")
    (tmp_path / "webui.log").write_text(PROOF.replace("08:23:14", "08:23:13"), encoding="utf8")
    history = RunHistory(tmp_path / "db", tmp_path)
    assert history.query()["items"][0]["process"] == "unknown"


def test_plausible_but_unsupported_format(tmp_path):
    (tmp_path / "manual_run.log").write_text(
        "===== [2026-12-13 08:23:14] 定时 执行 =====\nno format\n", encoding="utf8"
    )
    report = RunHistory(tmp_path / "db", tmp_path).query()
    assert "未识别" in report["warning"]
    assert report["items"][0]["outcome"] == "unknown"


@pytest.mark.parametrize("suffix", ["2026-12-12", "1"])
def test_midnight_rotation_ignores_copy_time(tmp_path, suffix):
    start = "2026-12-12 23:59:14"
    end = "2026-12-13 00:02:00"
    text = SCHEDULED.replace("2026-12-13 08:23:", "2026-12-12 23:59:")
    (tmp_path / "manual_run.log").write_text(text, encoding="utf8")
    previous = tmp_path / f"webui.log.{suffix}"
    current = tmp_path / "webui.log"
    previous.write_text(f"{start} - INFO - 定时任务触发：示例\n", encoding="utf8")
    current.write_text(f"{end} - INFO - 定时任务完成：退出码 0\n", encoding="utf8")
    # 复制备份后，旧文件的修改时间可能反而更晚。
    os.utime(current, (1000, 1000))
    data = RunHistory(tmp_path / "db", tmp_path).query(day="2026-12-12")
    assert data["items"][0]["finished_at"] == end
    assert data["items"][0]["outcome"] == "complete"


def test_stale_collector_does_not_erase_saved_reports(tmp_path, monkeypatch):
    (tmp_path / "manual_run.log").write_text(MANUAL, encoding="utf8")
    db = tmp_path / "history.sqlite3"
    writer = RunHistory(db, tmp_path)
    reader = RunHistory.readonly(db)
    clock = [1000]
    monkeypatch.setattr("runtime.run_history.time.time", lambda: clock[0])
    writer.sync()
    first = reader.query()
    assert not first["warning"]
    clock[0] += 125
    stale = reader.query()
    assert "未及时更新" in stale["warning"] and first["items"] == stale["items"]
    writer.sync()
    assert reader.query() == first
    with pytest.raises(ValueError):
        reader.deliver(lambda event: None)
