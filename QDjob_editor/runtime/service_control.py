"""本机控制通道。单个待办槽只传动作和脱敏回执，服务启动时丢弃上次的待办。"""

import json
import os
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

from runtime.execution import UNCERTAIN
from runtime.local_files import process_lock

ACTIONS = ("status", "activate", "pause", "manual", "stop")
DB = ".qdjob-control.sqlite3"
LOCK = ".qdjob-service.lock"
OFFLINE = {"ok": False, "reason": "offline", "message": "执行服务未运行或尚未就绪"}
STALE = {"ok": False, "reason": "stale", "message": "服务主循环心跳已过期"}
RESTARTED = {"ok": False, "reason": "restarted", "message": "执行服务已重启，请先重新核对状态"}


def heartbeat(workdir):
    # 只刷新锁文件时间，不能替换已加锁的文件。
    os.utime(workdir / LOCK, None)


def health(workdir):
    """检查主循环是否存活，无需读写控制槽，也不要求候选端处于激活状态。"""
    lock = workdir / LOCK
    if not lock.is_file() or not (workdir / DB).is_file():
        return OFFLINE.copy()
    with process_lock(lock) as free:
        if free:
            return OFFLINE.copy()
    if not 0 <= time.time() - lock.stat().st_mtime < 30:
        return STALE.copy()
    return {"ok": True}


@contextmanager
def controller(workdir):
    """先取得实例锁，再清理遗留请求。第二个进程不能撤销当前实例的交接。"""
    with process_lock(workdir / LOCK) as acquired:
        if not acquired:
            raise FileExistsError("候选执行服务已经启动")
        with closing(sqlite3.connect(workdir / DB)) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS control (slot INTEGER PRIMARY KEY, "
                    "id TEXT, action TEXT, expires REAL, reply TEXT)"
                )
                conn.execute("DELETE FROM control")
                conn.execute("CREATE TABLE IF NOT EXISTS instance (started_ns INTEGER NOT NULL)")
                conn.execute("DELETE FROM instance")
                conn.execute("INSERT INTO instance VALUES (?)", (time.perf_counter_ns(),))
            heartbeat(workdir)
            yield conn


def dispatch(conn, handle):
    """只由持锁的主循环串行调用。执行时不占数据库写锁。"""
    row = conn.execute("SELECT id,action,expires FROM control WHERE slot=1 AND reply IS NULL").fetchone()
    if row is None or time.monotonic() >= row[2]:
        return
    ident, action, _ = row
    result = handle(action) if action in ACTIONS else {"ok": False, "reason": "invalid"}
    with conn:
        conn.execute("UPDATE control SET reply=? WHERE id=?", (json.dumps(result), ident))


def request(workdir, action, timeout=15):
    """等待当前实例的回执。超时不重发，调用方须先核对运行状态。"""
    if action not in ACTIONS:
        raise ValueError("不支持的控制操作")
    issued = time.perf_counter_ns()
    deadline = time.monotonic() + timeout
    workdir = Path(workdir).resolve()
    db = workdir / DB
    current = health(workdir)
    if not current["ok"]:
        return current
    ident = uuid.uuid4().hex
    with closing(sqlite3.connect(db.as_uri() + "?mode=rw", uri=True)) as conn:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            # 同一主机的单调时钟不受校时影响。重启清理和写入请求使用同一把事务锁。
            instance = conn.execute("SELECT started_ns FROM instance").fetchone()
            if not instance or issued <= instance[0]:
                return RESTARTED.copy()
            if time.monotonic() >= deadline:
                return UNCERTAIN.copy()
            conn.execute("DELETE FROM control WHERE expires<=?", (time.monotonic(),))
            inserted = conn.execute(
                "INSERT OR IGNORE INTO control VALUES (1,?,?,?,NULL)", (ident, action, deadline)
            )
            if not inserted.rowcount:
                return {"ok": False, "reason": "occupied", "message": "已有控制请求待处理"}
        while time.monotonic() < deadline:
            row = conn.execute("SELECT reply FROM control WHERE id=?", (ident,)).fetchone()
            if row is None:
                break
            if row[0] is not None:
                with conn:
                    conn.execute("DELETE FROM control WHERE id=?", (ident,))
                return json.loads(row[0])
            time.sleep(0.04)
    return UNCERTAIN.copy()
