"""用虚构输入验收源码命令、批次监督和只读报告。"""

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from QDjob.task_processor import TaskProcessor
from core.web_config import TASK_NAMES
from runtime.execution import ExecutionGate
from runtime.run_history import RunHistory


ROOT = Path(__file__).resolve().parents[1]
QDJOB_SOURCE = str(ROOT / "QDjob")
sys.path.insert(0, QDJOB_SOURCE)
from QDjob.QDjob import QidianClient, QidianError
sys.path.remove(QDJOB_SOURCE)
ENTRY = ROOT / "QDjob" / "main.py"
PYTHON = [sys.executable, "-I", "-S", "-B", "-X", "utf8"]


def command(config):
    return [*PYTHON, ENTRY, "--simulate", config]


def run_cli(args, workdir):
    return subprocess.run(args, cwd=workdir, capture_output=True, encoding="utf8", timeout=10)


def test_isolated_source_precheck_from_unrelated_workdir(tmp_path):
    config = tmp_path / "虚构配置.json"
    work = tmp_path / "独立目录"
    gate = ExecutionGate(work, command(config))
    receipt = gate.submit("manual")
    assert receipt["ok"]
    result = gate.wait(receipt["id"], timeout=10)
    report, = RunHistory(tmp_path / "history.db", work / "logs").query()["items"]
    assert result["state"] == "closed" and report["id"] == receipt["id"]
    assert result["exit_code"] == report["exit_code"] == 2
    assert (report["process"], report["outcome"], report["issues"]) == ("error", "failed", ["预检查失败"])
    assert report["started"] == 0 and not config.exists()


def test_sunday_source_batch_reaches_read_only_report(tmp_path):
    from webapp.web_editor import create_app

    config = tmp_path / "模拟.json"
    config.write_text(json.dumps({
        "simulation": True,
        "date": "2026-12-13",
        "users": [{"username": "样例甲", "readtime": True},
                  {"username": "样例乙", "tasks": {"游戏中心任务": False}}],
    }), encoding="utf8")
    work = tmp_path / "state"
    gate = ExecutionGate(work, command(config))
    receipt = gate.submit("scheduled")
    assert receipt["ok"] and gate.wait(receipt["id"], timeout=10)["exit_code"] == 0
    db = tmp_path / "reports.db"
    history = RunHistory(db, work / "logs")
    history.sync()
    RunHistory(db, work / "logs").sync()
    web = create_app(workdir=tmp_path / "web", report_db=db, password="temporary-only").test_client()
    assert web.get("/api/runs").status_code == 401
    assert web.post("/api/auth/login", json={"password": "temporary-only"}).status_code == 200
    assert web.get("/run").status_code == 200
    page = web.get("/api/runs?trigger=scheduled").json["data"]
    assert not page["warning"] and page["total"] == 1
    report, = page["items"]
    assert report["id"] == receipt["id"] and report["finished_at"]
    assert report["simulation_date"] == "2026-12-13" and report["simulation"] is True
    assert (report["users"], report["started"], report["completed"], report["skipped"]) == (2, 18, 18, 1)
    assert (report["process"], report["outcome"]) == ("normal", "complete")
    assert [t["task"] for t in report["tasks"] if t["user"] == 1][-3:] == [
        "阅读时长上报", "每周自动兑换章节卡", "章节卡信息推送",
    ]
    assert [(t["user"], t["task"]) for t in report["tasks"] if t["status"] == "skipped"] == [(2, "游戏中心任务")]
    assert "样例" not in gate.log.read_text(encoding="utf8")


def test_empty_users_are_explicit_and_never_fall_back_to_business_config(tmp_path):
    sample = tmp_path / "empty.json"
    sample.write_text('{"simulation": true, "date": "2026-12-14", "users": []}', encoding="utf8")
    work = tmp_path / "batch"
    work.mkdir()
    (work / "config.json").write_text("必须忽略此文件", encoding="utf8")
    gate = ExecutionGate(work, command(sample))
    receipt = gate.submit("manual")
    assert receipt["ok"] and gate.wait(receipt["id"], timeout=10)["exit_code"] == 0
    history = RunHistory(tmp_path / "history.db", work / "logs")
    page = history.query()
    report, = page["items"]
    assert report["outcome"] == "no_tasks" and report["simulation"] is True
    assert report["users"] == report["started"] == 0 and not page["warning"]
    assert not page["previews"]
    assert (work / "config.json").read_text(encoding="utf8") == "必须忽略此文件"


def test_invalid_demo_is_rejected_before_any_user_starts(tmp_path):
    fake = "SYNTHETIC_MARKER_DO_NOT_PRINT"
    sample = tmp_path / "invalid.json"
    for item in [
        {"tasks": {"签到任务": 1}}, {"tasks": {"未知任务": True}}, {"readtime": 1},
        {"push_services": [fake]}, {"outcomes": {"签到任务": fake}},
        {"outcomes": {"每日抽奖任务": "already_signed"}}, {"outcomes": {"未知任务": "success"}},
    ]:
        sample.write_text(json.dumps({"simulation": True, "date": "2026-12-14", "users": [
            {"username": fake}, item,
        ]}), encoding="utf8")
        result = run_cli(command(sample), tmp_path)
        assert result.returncode == 2
        log = result.stdout + result.stderr
        assert "预检查失败" in log and "开始处理用户" not in log and fake not in log


def test_exception_in_one_demo_user_does_not_mix_the_next_user(tmp_path):
    sample = tmp_path / "demo.json"
    sample.write_text(json.dumps({
        "simulation": True, "date": "2026-12-14",
        "users": [{"outcomes": {"签到任务": "timeout"}},
                  {"outcomes": {"签到任务": "already_signed", "每日抽奖任务": "attention"}}],
    }), encoding="utf8")
    gate = ExecutionGate(tmp_path, command(sample))
    receipt = gate.submit("manual")
    assert receipt["ok"] and gate.wait(receipt["id"], timeout=10)["exit_code"] == 0
    history = RunHistory(tmp_path / "demo.db", tmp_path / "logs")
    report, = history.query()["items"]
    assert report["outcome"] == "partial" and report["simulation"] is True
    assert (report["started"], report["failed"], report["attention"], report["completed"]) == (9, 1, 1, 7)
    assert [(t["user"], t["reason"]) for t in report["tasks"][:2]] == [(1, "接口超时"), (2, "今日已签到")]
    assert history.previews() == []


@pytest.mark.parametrize("day,readtime,count", [
    ("2026-12-14", False, 8), ("2026-12-13", False, 9),
    ("2026-12-14", True, 9), ("2026-12-13", True, 10),
])
def test_calendar_and_reading_conditions(tmp_path, day, readtime, count):
    sample = tmp_path / "calendar.json"
    sample.write_text(json.dumps({"simulation": True, "date": day, "users": [{"readtime": readtime}]}),
                      encoding="utf8")
    result = run_cli(command(sample), tmp_path)
    assert result.returncode == 0
    names = [line.split("开始执行任务: ")[1] for line in result.stderr.splitlines() if "开始执行任务: " in line]
    assert len(names) == count and names[-1] == "章节卡信息推送"
    expected = set(TASK_NAMES)
    if not readtime:
        expected.remove("阅读时长上报")
    if day != "2026-12-13":
        expected.remove("每周自动兑换章节卡")
    assert set(names) == expected


def test_bad_documents_never_start_tasks(tmp_path):
    sample = tmp_path / "bad.json"
    for document in [
        '{"simulation":true,"date":"2026-12-13","users":[],"users":[{}]}',
        '{"simulation":true,"date":"2026-02-30","users":[]}',
        '{"simulation":true,"date":"20261213","users":[]}',
        '{"simulation":1,"date":"2026-12-13","users":[{}]}',
        '{"simulation":true,"date":"2026-12-13","users":[{},{},{},{}]}',
        '{"simulation":true,"date":"2026-12-13","users":[]}' + ' ' * 65536,
    ]:
        sample.write_text(document, encoding="utf8")
        result = run_cli(command(sample), tmp_path)
        assert result.returncode == 2 and "预检查失败" in result.stderr
        assert "开始处理用户" not in result.stderr


def test_entrypoint_loads_only_the_selected_branch(tmp_path):
    # 只复制启动壳。即使回归失败也没有业务客户端可加载。
    package = tmp_path / "QDjob"
    package.mkdir()
    for filename in ("__init__.py", "main.py"):
        shutil.copyfile(ENTRY.with_name(filename), package / filename)
    entry = package / "main.py"
    assert run_cli([*PYTHON, entry], tmp_path).returncode == 2
    (package / "helper.py").write_text('TEXT = "ok"', encoding="utf8")
    (package / "QDjob.py").write_text(
        'from helper import TEXT\nclass MainApp:\n    def run(self):\n        print(TEXT)\n', encoding="utf8")
    module = [sys.executable, "-B", "-S", "-X", "utf8"]
    check = run_cli([*module, "-c", 'import QDjob.main, sys; assert "QDjob.QDjob" not in sys.modules'], tmp_path)
    assert check.returncode == 0 and not check.stdout
    for args in ([*PYTHON, entry], [*module, "-m", "QDjob.main"]):
        help_page = run_cli([*args, "--help"], tmp_path)
        assert help_page.returncode == 0 and "--simulate" in help_page.stdout
        result = run_cli(args, tmp_path)
        assert result.returncode == 0 and result.stdout.strip() == "ok", result.stderr


@pytest.mark.parametrize("missing,code,outcome", [(False, 0, "complete"), (True, 2, "failed")])
def test_supervised_cli_writes_one_durable_report_and_refuses_reuse(tmp_path, missing, code, outcome, monkeypatch):
    config = tmp_path / "sample.json" if missing else ROOT / "deploy" / "source-demo.json"
    destination = tmp_path / "新建演练"
    args = [*PYTHON, ROOT / "QDjob_editor" / "run_source.py", "--simulate", config,
            "--output", destination, "--trigger", "scheduled"]
    (tmp_path / "main.py").write_text('raise RuntimeError("不应搜索工作目录")', encoding="utf8")
    first = run_cli(args, tmp_path)
    assert first.returncode == code, first.stderr
    receipt = json.loads(first.stdout)
    assert receipt["simulation"] is True and receipt["exit_code"] == code
    assert receipt["outcome"] == outcome and receipt["trigger"] == "scheduled"
    assert receipt.get("simulation_date") == (None if missing else "2026-12-13")
    assert receipt["started"] == (0 if missing else 18)
    second = run_cli(args, tmp_path)
    assert second.returncode == 1 and "新建" in second.stderr and not second.stdout
    history = RunHistory.readonly(destination / "history" / "reports.sqlite3")
    report, = history.query()["items"]
    assert report["id"] == receipt["id"] and report["finished_at"]
    assert report["exit_code"] == code and not history.previews()
    logs = destination / "work" / "logs"
    assert (logs / "manual_run.log").is_file()
    # 一次性归档无需心跳。若同一库随后交给常驻采集器，恢复常规超时检查。
    now = time.time()
    monkeypatch.setattr("runtime.run_history.time.time", lambda: now + 600)
    assert not history.query()["warning"]
    RunHistory(destination / "history" / "reports.sqlite3", logs).sync()
    assert not history.query()["warning"]
    monkeypatch.setattr("runtime.run_history.time.time", lambda: now + 1200)
    assert "未及时更新" in history.query()["warning"]


def test_date_marker_is_valid_only_for_offline_reports():
    from runtime.run_reports import summarize

    marker = "离线演练，任务结果均为模拟数据"
    day = "模拟任务日期: 2026-12-13"
    for messages in ([day], [marker, day + "SYNTHETIC_ONLY"], [marker, "模拟任务日期: 2026-02-31"]):
        report = summarize({"messages": messages, "end": "closed", "exit_code": 0})
        assert "simulation_date" not in report and "SYNTHETIC_ONLY" not in str(report)
        assert report["outcome"] == "unknown"


@pytest.mark.parametrize("status,continues", [
    ("Unauthorized", False), ("stop", True), ("captcha", True), ("timeout", False), ("captcha_failed", True),
])
def test_processor_decides_whether_to_continue_for_this_user(status, continues, caplog):
    user = SimpleNamespace(tasks={"签到任务": True})
    client = SimpleNamespace(reset_timeout_state=lambda: None)
    runner = TaskProcessor(client, user)
    result = {"status": status, "msg": "合成结果", "captcha_data": {"sample": "SYNTHETIC_ONLY"}}
    with caplog.at_level("DEBUG", logger="Qidian"):
        assert runner.run_task("签到任务", lambda: result) is continues
    assert runner.task_results["签到任务"]["status"] == status
    assert "SYNTHETIC_ONLY" not in caplog.text


def test_only_retryable_results_are_retried_and_disabled_tasks_are_never_called():
    user = SimpleNamespace(tasks={"签到任务": True, "每日抽奖任务": True, "游戏中心任务": False})
    runner = TaskProcessor(SimpleNamespace(reset_timeout_state=lambda: None), user, retry_attempts=2)
    attempts = iter([{"status": "failed"}, {"status": "success"}])
    assert runner.run_task("签到任务", lambda: next(attempts))
    assert runner.task_results["签到任务"]["status"] == "success"
    assert runner.run_task("每日抽奖任务", lambda: None)
    assert runner.task_results["每日抽奖任务"]["status"] == "failed"
    assert runner.run_task("游戏中心任务", lambda: pytest.fail("禁用任务被调用"))
    assert "游戏中心任务" not in runner.task_results


def test_uncertain_side_effect_result_is_not_retried():
    user = SimpleNamespace(tasks={"每周自动兑换章节卡": True})
    runner = TaskProcessor(SimpleNamespace(reset_timeout_state=lambda: None), user, retry_attempts=3)
    calls = []

    def uncertain_exchange():
        calls.append("exchange")
        return {"status": "outcome_unknown", "msg": "兑换请求已提交，响应未确认"}

    assert runner.run_task("每周自动兑换章节卡", uncertain_exchange) is False
    assert calls == ["exchange"]
    assert runner.task_results["每周自动兑换章节卡"]["status"] == "outcome_unknown"


def test_ban1_account_runs_only_daily_checkin():
    calls = []
    user = SimpleNamespace(
        tasks={name: True for name in TASK_NAMES},
        readtime_task_config={"enabled": True},
    )
    client = SimpleNamespace(
        reset_timeout_state=lambda: None,
        qdsign=lambda: calls.append("签到任务") or {"status": "success", "msg": "已签到"},
    )

    runner = TaskProcessor(client, user, retry_attempts=1)
    runner.process_all_tasks(ban_id=1)

    assert calls == ["签到任务"]
    assert list(runner.task_results) == ["签到任务"]


def test_risk_check_preserves_ban_id():
    client = object.__new__(QidianClient)
    client._make_sdk_request = lambda *args, **kwargs: {
        "Result": 0,
        "Data": {"RiskConf": {"BanId": "1"}},
    }

    result = client.check_riskstatus()

    assert result["ban_id"] == 1
    assert result["risk_status"] is True


def test_ban1_checkin_solves_captcha_and_retries(monkeypatch):
    import types
    from unittest.mock import Mock

    captcha_module = types.ModuleType("Captcha")
    captcha_module.main = Mock(
        return_value={"code": 0, "randstr": "rand", "ticket": "ticket"}
    )
    monkeypatch.setitem(sys.modules, "Captcha", captcha_module)

    client = object.__new__(QidianClient)
    client.tokenid = ""
    client.config = SimpleNamespace(user_agent="test-agent")
    client._make_qd_request = Mock(side_effect=[
        {
            "is_captcha": True,
            "captcha_data": {
                "BanId": 1,
                "CaptchaAId": "198420051",
                "SessionKey": "session-key",
            },
        },
        {"Result": 0, "Data": {"HasCheckIn": 1}},
    ])

    result = client.qdsign()

    assert result == {"status": "success", "msg": "签到成功"}
    assert client._make_qd_request.call_count == 2
    retry_data = client._make_qd_request.call_args_list[1].kwargs["data"]
    assert retry_data["banId"] == "1"
    assert retry_data["captchaTicket"] == "ticket"
    assert retry_data["captchaRandStr"] == "rand"
    captcha_module.main.assert_called_once_with(
        tokenid="",
        captcha_a_id="198420051",
        user_agent="test-agent",
    )


def test_chapter_card_exchange_connection_failure_is_reported_as_uncertain():
    client = object.__new__(QidianClient)
    calls = []

    def request(url, *, data=None, method="GET"):
        calls.append((method, url))
        if method == "POST":
            raise QidianError("connection lost after request submission")
        return {"Result": 0, "Data": {
            "Balance": 100,
            "Goods": [{"GoodsId": 7, "GoodsScore": 50, "ChapterCardCount": 5}],
        }}

    client._make_sdk_request = request

    result = client.weekly_exchange_card()

    assert result["status"] == "outcome_unknown"
    assert calls[-1][0] == "POST"
