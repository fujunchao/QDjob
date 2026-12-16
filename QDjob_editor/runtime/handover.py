"""调度交接。只读取原调度器的计划与标记，交接状态存入候选端的执行库。"""

import re
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime
from pathlib import Path

from runtime.cron_rules import DISABLE_MARK, match_cron
from runtime.execution import RUN_STATE_FILE, _supervisor_lock

REASONS = {
    "legacy_enabled": "原调度仍启用",
    "legacy_busy": "原执行器存在运行标记",
    "source_error": "原计划或停用标记无法确认",
    "changed": "原计划与交接计划不一致",
    "paused": "候选调度已暂停或交接批次已变化",
    "transition_minute": "交接当分钟内不触发任务",
    "not_due": "当前时间未到计划执行时间",
    "already_checked": "本分钟已检查或时钟回退，不补跑",
    "busy": "有在途任务或结果未确认",
    "owned": "已有生效的交接记录",
}


def _rejected(reason):
    return {"ok": False, "reason": reason, "message": REASONS[reason]}


def _expression(text):
    """只接受调度器可识别、字段范围明确的五段式数值计划。"""
    fields = text.split()
    bounds = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 6)]
    if len(fields) != 5:
        raise ValueError("需要五段式定时表达式")
    for field, (low, high) in zip(fields, bounds, strict=True):
        for part in field.split(","):
            match = re.fullmatch(r"(\*|[0-9]{1,2})(?:-([0-9]{1,2}))?(?:/([0-9]{1,2}))?", part)
            if not match or int(match[3] or 1) == 0 or (match[1] == "*" and match[2]):
                raise ValueError("不支持的定时表达式")
            if match[1] != "*" and not low <= int(match[1]) <= int(match[2] or match[1]) <= high:
                raise ValueError("定时字段超出范围")
    return " ".join(fields)


def inspect_source(source, expected):
    """不读取用户配置、登录数据或进程标记内容。缺少计划时不代入默认时间。"""
    source = Path(source)
    cron = source / "crontab.txt"
    disabled = source / DISABLE_MARK
    issues = []
    try:
        if cron.is_symlink() or not cron.is_file() or cron.stat().st_size > 4096:
            raise ValueError("计划不可读")
        lines = [
            s.strip()
            for s in cron.read_text(encoding="utf-8-sig").splitlines()
            if s.strip() and not s.lstrip().startswith("#")
        ]
        if len(lines) != 1:
            raise ValueError("需要唯一的计划")
        expression = _expression(lines[0])
        if expression != _expression(expected):
            issues.append("changed")
        if disabled.is_symlink() or (disabled.exists() and not disabled.is_file()):
            raise ValueError("无效的停用标记")
        if not disabled.is_file():
            issues.append("legacy_enabled")
        marker = source / RUN_STATE_FILE
        if marker.is_symlink() or marker.exists():
            issues.append("legacy_busy")
    except (OSError, ValueError):
        return {"expression": None, "issues": ["source_error"]}
    return {"expression": expression, "issues": issues}


def _busy(conn, gate):
    return gate.marker.exists() or bool(
        conn.execute("SELECT 1 FROM executions WHERE state='running'").fetchone()
    )


class ScheduleHandover:
    """同一候选工作目录只有一个生效的交接编号。重启不会隐式获得提交权。"""

    def __init__(self, gate, source, expected):
        self.gate = gate
        self.source = Path(source).resolve()
        if (
            self.source == gate.workdir
            or self.source in gate.workdir.parents
            or gate.workdir in self.source.parents
        ):
            raise ValueError("原目录和候选目录必须独立")
        self.expression = _expression(expected)
        self.revision = None
        self._last_checked = None
        with closing(sqlite3.connect(gate.db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS handover (slot INTEGER PRIMARY KEY, revision TEXT, "
                "source TEXT NOT NULL, expression TEXT NOT NULL, switched INTEGER)"
            )
            conn.execute(
                "INSERT OR IGNORE INTO handover VALUES (1,NULL,?,?,NULL)",
                (str(self.source), self.expression),
            )
            pair = conn.execute("SELECT source,expression FROM handover WHERE slot=1").fetchone()
            if pair != (str(self.source), self.expression):
                raise ValueError("候选目录已绑定其他交接计划")

    def activate(self):
        # 与执行监督和离线备份共用非阻塞锁，避免交接在多目录快照中途生效。
        with _supervisor_lock(self.gate.workdir) as acquired:
            if not acquired:
                return _rejected("busy")
            with closing(sqlite3.connect(self.gate.db)) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                issues = inspect_source(self.source, self.expression)["issues"]
                if issues:
                    return _rejected(issues[0])
                if _busy(conn, self.gate):
                    return _rejected("busy")
                if conn.execute("SELECT revision FROM handover WHERE slot=1").fetchone()[0]:
                    return _rejected("owned")
                revision = uuid.uuid4().hex
                conn.execute(
                    "UPDATE handover SET revision=?,switched=? WHERE slot=1",
                    (revision, int(self.gate.clock() // 60)),
                )
        self.revision = revision
        return {"ok": True}

    def submit(self, trigger):
        if trigger == "scheduled":
            return self.tick()
        return self.gate.submit(trigger, revision=self.revision)

    def tick(self):
        """仅检查当前分钟。先登记本轮观察，即使提交失败也不在本分钟内重试。"""
        revision = self.revision
        if not revision:
            return _rejected("paused")
        with closing(sqlite3.connect(self.gate.db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            now = self.gate.clock()
            denied = check_submission(conn, revision, "scheduled", now)
            if denied and denied["reason"] != "not_due":
                return denied
            minute = int(now // 60)
            if self._last_checked is not None and minute <= self._last_checked:
                return _rejected("already_checked")
            self._last_checked = minute
            if denied:
                return denied
        # 释放写事务后再启动监督进程。执行器会在准入事务中再次确认交接编号和计划。
        return self.gate.submit("scheduled", revision=revision, expected_minute=minute)

    def pause(self):
        # 先撤销提交权，再核对在途执行。旧调度由运维人员在确认后单独恢复。
        with closing(sqlite3.connect(self.gate.db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE handover SET revision=NULL WHERE slot=1")
            minute = int(self.gate.clock() // 60)
            recent = conn.execute("SELECT 1 FROM executions WHERE minute>=?", (minute,)).fetchone()
            switched = conn.execute("SELECT switched FROM handover WHERE slot=1").fetchone()[0]
            reasons = inspect_source(self.source, self.expression)["issues"]
            if _busy(conn, self.gate):
                reasons.append("busy")
            if recent or (switched is not None and switched >= minute):
                reasons.append("transition_minute")
        self.revision = None
        return {"safe_to_resume": not reasons, "issues": reasons}


def check_submission(conn, revision, trigger, timestamp):
    """调用者在同一个写事务里检查交接编号并占用执行分钟，避免回滚与启动交错。"""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='handover'").fetchone():
        return _rejected("paused") if revision else None
    row = conn.execute("SELECT revision,source,expression,switched FROM handover WHERE slot=1").fetchone()
    if not row or not revision or row[0] != revision:
        return _rejected("paused")
    _, source, expression, switched = row
    issues = inspect_source(source, expression)["issues"]
    if issues:
        conn.execute("UPDATE handover SET revision=NULL WHERE slot=1")
        return _rejected(issues[0])
    if int(timestamp // 60) <= switched:
        return _rejected("transition_minute")
    if trigger == "scheduled" and not match_cron(expression, datetime.fromtimestamp(timestamp)):
        return _rejected("not_due")
    return None
