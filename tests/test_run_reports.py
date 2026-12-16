"""离线报告验收。只使用合成数据。"""

import json
from pathlib import Path

import pytest
from runtime.run_reports import summarize

CASES = json.loads((Path(__file__).parent / "fixtures" / "run_reports.json").read_text("utf-8"))


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_batch_report(case):
    report = summarize(case["batch"])
    assert {key: report[key] for key in case["expected"]} == case["expected"]
    assert summarize(case["batch"]) == report
    assert "样例" not in json.dumps(report, ensure_ascii=False)


def test_conflicting_events_and_untrusted_text():
    token = "ONLY_IN_SOURCE_98360"
    finish = f"任务[签到任务]执行完成: {token}"
    batch = {
        "end": "closed",
        "exit_code": 0,
        "messages": [
            f"开始处理用户: {token}",
            "开始执行任务: 签到任务",
            finish,
            finish,
            f"其它消息 {token}",
        ],
    }
    assert summarize(batch)["completed"] == 1
    batch["messages"].append(f"任务[签到任务]执行异常: {token}")
    assert summarize(batch)["outcome"] == "unknown"
    assert token not in json.dumps(summarize(batch))
    for event in ["开始执行任务: " + token, finish]:
        assert summarize(dict(batch, messages=[event]))["outcome"] == "unknown"
    batch["messages"] = [
        "开始处理用户: 甲",
        "用户[甲]刷新cookies后福利中心仍登录失效，跳过该用户执行下一个用户",
    ]
    assert summarize(batch)["blocked_users"] == 1


def test_uncertain_chapter_card_exchange_is_reported_for_manual_review_without_details():
    private = "exchange-response-private-marker"
    report = summarize({
        "messages": [
            "开始处理用户: 虚构用户",
            "开始执行任务: 每周自动兑换章节卡",
            f"任务[每周自动兑换章节卡]结果无法确认，停止后续任务并等待人工核对: {private}",
        ],
        "end": "closed",
        "exit_code": 0,
    })

    assert report["attention"] == 1
    assert report["outcome"] == "attention"
    assert report["tasks"][0]["reason"] == "兑换结果待人工核对"
    assert private not in json.dumps(report, ensure_ascii=False)


@pytest.mark.parametrize(
    "task, detail, expected",
    [
        ("签到任务", "今日已签到", "今日已签到"),
        ("签到任务", "签到成功", "本次签到成功"),
        ("签到任务", "签到成功 未知字段", "执行完成"),
        ("签到任务", "结果未知：今日已签到", "执行完成"),
        ("激励碎片任务", "今日已签到", "执行完成"),
    ],
)
def test_only_exact_signin_terminal_refines_the_reason(task, detail, expected):
    finish = f"任务[{task}]执行完成: {detail}"
    report = summarize(
        {
            "messages": ["开始处理用户: 样例", f"开始执行任务: {task}", finish, finish],
            "end": "closed",
            "exit_code": 0,
        }
    )
    assert report["tasks"] == [dict(user=1, task=task, status="completed", reason=expected)]
    assert report["outcome"] == "complete" and report["started"] == report["completed"] == 1
    assert "未知字段" not in str(report)


def test_missing_signin_cannot_borrow_another_task_or_users_result():
    report = summarize(
        {
            "messages": [
                "开始处理用户: 样例甲",
                "开始执行任务: 签到任务",
                "开始执行任务: 章节卡任务",
                "任务[章节卡任务]执行完成: 已领取",
                "开始处理用户: 样例乙",
                "开始执行任务: 签到任务",
                "任务[签到任务]执行完成: 今日已签到",
            ],
            "end": "closed",
            "exit_code": 0,
        }
    )
    assert report["outcome"] == "unknown" and report["unresolved"] == 1
    assert report["tasks"] == [
        dict(user=1, task="签到任务", status="unresolved", reason="缺少结果"),
        dict(user=1, task="章节卡任务", status="completed", reason="执行完成"),
        dict(user=2, task="签到任务", status="completed", reason="今日已签到"),
    ]


GAME = "游戏中心任务"
PENDING = "游戏中心任务已完成，奖励未领取"
CLAIM = "开始领取游戏中心任务奖励"
CLAIMED = "游戏任务领取成功"
FAILED = "游戏中心任务领取失败"
DONE = "任务[游戏中心任务]执行完成: 任务已完成"
EXHAUSTED = "任务[游戏中心任务]执行失败，已达到最大重试次数"


def game_report(*events):
    return summarize({
        "messages": ["开始处理用户: 样例甲", f"开始执行任务: {GAME}", "开始第1次尝试", *events],
        "exit_code": 0, "end": "closed",
    })


@pytest.mark.parametrize("events,status,reason", [
    ([PENDING], "unresolved", "曾待领取，缺少结果"),
    ([PENDING, CLAIM, CLAIMED], "unresolved", "缺少结果"),
    ([PENDING, CLAIM, CLAIMED, DONE, DONE], "completed", "游戏奖励已领取"),
    ([PENDING, CLAIM, FAILED, EXHAUSTED, EXHAUSTED], "failed", "游戏奖励领取失败"),
    (["游戏中心任务未找到", EXHAUSTED], "failed", "未找到游戏中心任务"),
    ([PENDING, CLAIM, FAILED, "任务[游戏中心任务]因接口超时终止，放弃本次执行: 样例"], "failed", "接口超时"),
    ([PENDING, CLAIM, "任务[游戏中心任务]因验证码中断: 样例"], "attention", "等待验证"),
    (["游戏中心任务已完成", DONE], "completed", "任务已完成，领取结果未知"),
    ([PENDING, DONE], "completed", "任务已完成，领取结果未知"),
    ([CLAIMED, DONE], "completed", "任务已完成，领取结果未知"),
    ([PENDING, CLAIM, CLAIMED + " 样例", DONE], "completed", "任务已完成，领取结果未知"),
    ([PENDING, CLAIM, FAILED, CLAIMED, DONE], "completed", "任务已完成，领取结果未知"),
    ([PENDING, CLAIM, CLAIMED, "开始第2次尝试", DONE], "completed", "任务已完成，领取结果未知"),
    ([PENDING, CLAIM, FAILED, "任务[游戏中心任务]第1次执行失败(样例)，正在重试...", EXHAUSTED], "failed", "重试耗尽"),
    (["游戏中心任务未找到", "任务[游戏中心任务]第1次执行异常: 样例，正在重试...", EXHAUSTED], "failed", "重试耗尽"),
    ([PENDING, CLAIM, FAILED, "开始第2次尝试", PENDING, CLAIM, CLAIMED, DONE], "completed", "游戏奖励已领取"),
])
def test_game_attempt_evidence(events, status, reason):
    report = game_report(*events)
    assert report["tasks"] == [dict(user=1, task=GAME, status=status, reason=reason)]
    assert report["started"] == report[status] == 1 and not report["issues"]
    if status == "unresolved":
        assert report["outcome"] == "unknown"
    assert "样例" not in str(report)


def test_game_evidence_is_local_to_user_task_and_attempt():
    report = game_report(PENDING, CLAIM, CLAIMED, "开始执行任务: 章节卡任务", DONE,
                         "开始处理用户: 样例乙", f"开始执行任务: {GAME}", PENDING, CLAIM, CLAIMED, DONE,
                         "开始处理用户: 样例丙", f"开始执行任务: {GAME}", "开始第1次尝试", DONE)
    assert [t["reason"] for t in report["tasks"]] == [
        "任务已完成，领取结果未知", "缺少结果", "任务已完成，领取结果未知", "任务已完成，领取结果未知",
    ]
    assert report["outcome"] == "unknown" and report["unresolved"] == 1


@pytest.mark.parametrize("task,detail,reason", [
    ("广告加点任务", "已完成可执行子任务，剩余1个需阅读解锁", "剩余1个子任务需阅读解锁"),
    ("广告加点任务", "已完成可执行子任务，剩余999个需阅读解锁", "剩余999个子任务需阅读解锁"),
    ("广告加点任务", "已完成可执行子任务，剩余0个需阅读解锁", "执行完成"),
    ("广告加点任务", "已完成可执行子任务，剩余01个需阅读解锁", "执行完成"),
    ("广告加点任务", "已完成可执行子任务，剩余1000个需阅读解锁", "执行完成"),
    ("广告加点任务", "已完成可执行子任务，剩余２个需阅读解锁", "执行完成"),
    ("广告加点任务", "已完成可执行子任务，剩余2个需阅读解锁 样例", "执行完成"),
    ("章节卡任务", "已完成可执行子任务，剩余2个需阅读解锁", "执行完成"),
    ("广告加点任务", "当前版本无广告·加点任务（仅新版本有效）", "当前无广告加点任务"),
    ("天降福利任务", "当前无天降福利任务（仅新版本有效）", "当前无天降福利任务"),
    ("每日抽奖任务", "任务已完成", "任务已完成"),
    ("签到任务", "任务已完成", "执行完成"),
    ("广告加点任务", "任务已完成，获得: 样例", "执行完成"),
])
def test_task_specific_results(task, detail, reason):
    report = summarize({"end": "closed", "messages": [
        "开始处理用户: 样例", f"开始执行任务: {task}", f"任务[{task}]执行完成: {detail}",
    ]})
    assert report["tasks"] == [dict(user=1, task=task, status="completed", reason=reason)]
    assert report["outcome"] == "complete" and report["skipped"] == 0


def test_pending_at_user_boundary_does_not_affect_next_user():
    report = game_report(PENDING, "开始处理用户: 样例乙", f"开始执行任务: {GAME}",
                         "开始第1次尝试", CLAIM, CLAIMED, DONE)
    assert [t["reason"] for t in report["tasks"]] == ["曾待领取，缺少结果", "任务已完成，领取结果未知"]
    assert report["outcome"] == "unknown" and report["started"] == 2


def test_conflicting_terminal_invalidates_claim_evidence():
    report = game_report(PENDING, CLAIM, CLAIMED, DONE, EXHAUSTED)
    assert report["outcome"] == "unknown" and report["issues"] == ["记录冲突"]
    assert "已领取" not in str(report)
    report = game_report(PENDING, CLAIM, CLAIMED, "游戏中心任务已完成", DONE)
    assert report["tasks"][0]["reason"] == "任务已完成，领取结果未知"
