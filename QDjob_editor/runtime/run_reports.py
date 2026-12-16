"""将一批日志正文归并成可持久化的脱敏报告，不依赖网页或执行器。"""

import re
from collections import Counter
from datetime import date

from core.web_config import TASK_NAMES

OUTCOMES = {
    "complete": "全部完成",
    "partial": "部分完成",
    "failed": "失败",
    "attention": "需人工处理",
    "running": "运行中",
    "unknown": "信息不足",
    "no_tasks": "无任务执行",
}
PROCESSES = {"normal": "正常退出", "error": "异常退出", "running": "运行中", "unknown": "未知"}
TRIGGERS = {"manual": "手动", "scheduled": "定时"}
COUNTS = ("completed", "failed", "attention", "stopped", "unresolved", "skipped")
# 只采集固定前缀对应的分类，绝不将后面的接口响应或异常文本写入报告。
TERMINALS = {
    "执行完成:": ("completed", "执行完成"),
    "已禁用，跳过执行": ("skipped", "已禁用"),
    "因验证码失败:": ("attention", "验证失败"),
    "因验证码中断:": ("attention", "等待验证"),
    "因未登录强行停止所有任务:": ("attention", "需重新登录"),
    "主动停止:": ("stopped", "主动停止"),
    "因接口超时终止，放弃本次执行:": ("failed", "接口超时"),
    "结果无法确认，停止后续任务并等待人工核对:": ("attention", "兑换结果待人工核对"),
    "执行失败，已达到最大重试次数": ("failed", "重试耗尽"),
    "执行异常:": ("failed", "执行异常"),
    "返回格式错误": ("failed", "返回格式错误"),
}


# 只认可上游明确给出的整条签到终态，不依据响应中的片段推断奖励到账。
SIGNIN_RESULTS = {
    "执行完成: 今日已签到": "今日已签到",
    "执行完成: 签到成功": "本次签到成功",
}

GAME = "游戏中心任务"
DONE = "执行完成: 任务已完成"
EXHAUSTED = "执行失败，已达到最大重试次数"
COMPLETIONS = {
    (name, DONE): "任务已完成"
    for name in ("激励碎片任务", "章节卡任务", "广告加点任务", "天降福利任务", "每日抽奖任务")
}
COMPLETIONS.update({
    (GAME, DONE): "任务已完成，领取结果未知",
    ("广告加点任务", "执行完成: 当前版本无广告·加点任务（仅新版本有效）"): "当前无广告加点任务",
    ("天降福利任务", "执行完成: 当前无天降福利任务（仅新版本有效）"): "当前无天降福利任务",
})
LOCKED = re.compile(r"执行完成: 已完成可执行子任务，剩余([1-9][0-9]{0,2})个需阅读解锁")
ATTEMPT = re.compile(r"开始第[1-9][0-9]*次尝试")
# 中间日志没有用户和任务标识。仅在顺序执行的当前尝试内接受完整、按序的证据。
STEPS = {
    "游戏中心任务已完成": (GAME, "started", "done"),
    "游戏中心任务已完成，奖励未领取": (GAME, "started", "pending"),
    "开始领取游戏中心任务奖励": (GAME, "pending", "claiming"),
    "游戏任务领取成功": (GAME, "claiming", "claimed"),
    "游戏中心任务领取失败": (GAME, "claiming", "failed"),
    "游戏中心任务未找到": (GAME, "started", "missing"),
    "未找到额外章节卡任务": ("章节卡任务", "started", "missing"),
}
ATTEMPT_RESULTS = {
    (GAME, "claimed", DONE): "游戏奖励已领取",
    (GAME, "failed", EXHAUSTED): "游戏奖励领取失败",
    (GAME, "missing", EXHAUSTED): "未找到游戏中心任务",
    ("章节卡任务", "missing", EXHAUSTED): "未找到章节卡任务",
}
PENDING_REASON = "曾待领取，缺少结果"
PREVIOUS_REASONS = {
    (name, "completed", reason): "执行完成" for (name, _), reason in COMPLETIONS.items()
}
PREVIOUS_REASONS[GAME, "unresolved", PENDING_REASON] = "缺少结果"
for (name, _, terminal), reason in ATTEMPT_RESULTS.items():
    status, previous = TERMINALS["执行完成:" if terminal == DONE else terminal]
    PREVIOUS_REASONS[name, status, reason] = previous


def previous_reason(task):
    """只回退本轮新增的固定说明，供交接时解释旧版摘要差异。"""
    name, status, reason = task["task"], task["status"], task["reason"]
    if name == "广告加点任务" and status == "completed" and re.fullmatch(r"剩余[1-9][0-9]{0,2}个子任务需阅读解锁", reason):
        return "执行完成"
    return PREVIOUS_REASONS.get((name, status, reason), reason)


def _outcome(count, end, issues):
    if end == "running":
        return "running"
    if end != "closed" or count["unresolved"] or "记录冲突" in issues or "批次不完整" in issues:
        return "unknown"
    if "预检查失败" in issues:
        return "failed"
    if count["completed"]:
        return (
            "partial" if (count["started"] > count["completed"] or count["blocked_users"]) else "complete"
        )
    if count["attention"] or count["blocked_users"]:
        return "attention"
    if count["failed"] or count["stopped"]:
        return "failed"
    return "no_tasks" if count["skipped"] else "unknown"


class Batch:
    """按顺序消费消息，只保留批内用户序号和已识别的状态。"""

    def __init__(self):
        self.users = 0
        self.simulation = False
        self.simulation_date = None
        self.empty_simulation = False
        self.tasks = {}
        self.active = None
        self.step = None
        self.details = {}
        self.blocked = {}
        self.issues = set()

    def _set_step(self, step):
        self.step = step
        if self.active == GAME:
            key = self.users, GAME
            if step in ("pending", "claiming"):
                self.details[key] = PENDING_REASON
            else:
                self.details.pop(key, None)

    def accept(self, message):
        if message == "离线演练，任务结果均为模拟数据":
            self.simulation = True
            return
        if self.simulation and message.startswith("模拟任务日期: "):
            raw = message.removeprefix("模拟任务日期: ")
            try:
                day = date.fromisoformat(raw)
            except ValueError:
                return
            if day.isoformat() == raw:
                self.simulation_date = raw
            return
        if self.simulation and message == "离线演练，用户列表为空":
            self.empty_simulation = True
            return
        if message.startswith("开始处理用户:"):
            self.active = self.step = None
            self.users += 1
            return
        if message.startswith("预检查失败，程序终止"):
            self.active = self.step = None
            self.issues.add("预检查失败")
            return
        if message.startswith("用户"):
            if message.endswith(("]未登录", "跳过该用户执行下一个用户")):
                self.blocked[self.users] = "需重新登录"
            elif message.endswith("初始化失败"):
                self.blocked[self.users] = "初始化失败"
            elif "放弃该用户本次执行" in message:
                self.blocked[self.users] = "前置检查失败"
            if self.users in self.blocked:
                self.active = self.step = None
            return
        attempt_detail = None
        if message.startswith("开始执行任务:"):
            name = message.partition(":")[2].strip()
            self.active = self.step = None
            event = ("unresolved", "缺少结果")
        elif message.startswith("开始第"):
            self._set_step("started" if self.active and ATTEMPT.fullmatch(message) else None)
            return
        elif message in STEPS:
            task, before, after = STEPS[message]
            self._set_step(after if self.active == task and self.step == before else None)
            return
        elif message.startswith("任务["):
            name, _, text = message[3:].partition("]")
            event = next((value for key, value in TERMINALS.items() if text.startswith(key)), None)
            if name == "签到任务" and text in SIGNIN_RESULTS:
                event = ("completed", SIGNIN_RESULTS[text])
            if not event:  # 包括中途重试
                self._set_step(None)
                if name != self.active:
                    self.active = None
                return
            if name == "广告加点任务" and (locked := LOCKED.fullmatch(text)):
                event = ("completed", f"剩余{locked[1]}个子任务需阅读解锁")
            elif detail := COMPLETIONS.get((name, text)):
                event = ("completed", detail)
            if self.active == name:
                attempt_detail = ATTEMPT_RESULTS.get((name, self.step, text))
            self.active = self.step = None
        else:
            return
        if not self.users or name not in TASK_NAMES:
            self.issues.add("批次不完整")
            return
        key = self.users, name
        old = self.tasks.get(key)
        if event[0] == "unresolved" and (not old or old == event):
            self.active = name
            self._set_step(None)
        if old == event:
            return
        if old and (old[0] != "unresolved" or event[0] == "skipped"):
            self.details.pop(key, None)
            self.issues.add("记录冲突")
        elif not old and event[0] not in ("unresolved", "skipped"):
            self.issues.add("批次不完整")
        else:
            self.tasks[key] = event
            self.details.pop(key, None)
            # 单独保存说明，重复终态仍按原状态去重，不重复消费尝试证据。
            if attempt_detail:
                self.details[key] = attempt_detail

    def report(self, end, exit_code):
        counts = Counter(status for status, reason in self.tasks.values())
        counts["started"] = len(self.tasks) - counts["skipped"]
        counts["blocked_users"] = len(self.blocked)
        process = "unknown"
        if end == "running":
            process = "running"
        elif type(exit_code) is int:
            process = "normal" if exit_code == 0 else "error"
        issues = sorted(self.issues)
        if end not in ("running", "closed"):
            issues.append("缺少结束记录")
        outcome = _outcome(counts, end, issues)
        if self.empty_simulation and not self.users and not issues and process == "normal" and end == "closed":
            outcome = "no_tasks"
        return {
            **({"simulation": True} if self.simulation else {}),
            **({"simulation_date": self.simulation_date} if self.simulation_date else {}),
            "process": process,
            "exit_code": exit_code if type(exit_code) is int else None,
            "outcome": outcome,
            "issues": issues,
            "users": self.users,
            **{key: counts[key] for key in (*COUNTS, "started", "blocked_users")},
            "tasks": [
                {"user": user, "task": task, "status": status, "reason": self.details.get((user, task), reason)}
                for (user, task), (status, reason) in self.tasks.items()
            ],
            "blocked": [{"user": user, "reason": reason} for user, reason in self.blocked.items()],
        }


def summarize(batch):
    state = Batch()
    for message in batch["messages"]:
        state.accept(message)
    return state.report(batch.get("end"), batch.get("exit_code"))
