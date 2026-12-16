"""只接受独立的虚构配置，不读取默认工作目录中的业务配置。"""

import json
import logging
import sys
from datetime import date
from functools import partial
from types import SimpleNamespace

from .task_processor import TASK_METHODS, TaskProcessor


logger = logging.getLogger("Qidian")

# 模拟数据只能选择固定的结果，不能传入日志正文、函数名或客户端参数。
OUTCOMES = {
    "success": ("success", "模拟完成"),
    "already_signed": ("success", "今日已签到"),
    "timeout": ("timeout", "模拟超时"),
    "attention": ("captcha", "模拟人工处理"),
    "stop": ("stop", "模拟停止"),
    "failed": ("failed", "模拟失败"),
}


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError
    return fields


def _document(stream):
    limit = 64 * 1024
    raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_fields)


def read_switches(stream):
    """管理端仅能指定完整的布尔开关表，不能提供日期、个人字段和模拟结果。"""
    data = _document(stream)
    if not isinstance(data, dict) or set(data) != {"simulation", "users"} or data["simulation"] is not True:
        raise ValueError
    users = data["users"]
    if not isinstance(users, list) or len(users) > 3:
        raise ValueError
    for user in users:
        if not isinstance(user, dict) or set(user) != {"tasks"}:
            raise ValueError
        tasks = user["tasks"]
        if not isinstance(tasks, dict) or tasks.keys() != TASK_METHODS.keys() or any(
            type(enabled) is not bool for enabled in tasks.values()
        ):
            raise ValueError
        # 模拟客户端始终提供时长条件，关闭开关时明确记录为跳过。
        user["readtime"] = True
    return users


def _read_config(path):
    if path is None:
        data = _document(sys.stdin.buffer)
    else:
        if path.is_symlink() or not path.is_file():
            raise ValueError
        with path.open("rb") as stream:
            data = _document(stream)
    if not isinstance(data, dict) or set(data) != {"simulation", "date", "users"} or data["simulation"] is not True:
        raise ValueError
    day = date.fromisoformat(data["date"])
    if day.isoformat() != data["date"]:
        raise ValueError
    users = data["users"]
    if not isinstance(users, list) or len(users) > 3:
        raise ValueError
    for user in users:
        if not isinstance(user, dict) or user.keys() - {"username", "readtime", "tasks", "outcomes"}:
            raise ValueError
        if not isinstance(user.get("username", ""), str) or not isinstance(user.get("readtime", False), bool):
            raise ValueError
        switches = user.get("tasks", {})
        if not isinstance(switches, dict) or any(
            name not in TASK_METHODS or type(enabled) is not bool for name, enabled in switches.items()
        ):
            raise ValueError
        outcomes = user.get("outcomes", {})
        if not isinstance(outcomes, dict) or any(
            name not in TASK_METHODS or not isinstance(value, str) or value not in OUTCOMES
            or (value == "already_signed" and name != "签到任务")
            for name, value in outcomes.items()
        ):
            raise ValueError
    return day, users


def _result(outcome):
    status, message = OUTCOMES[outcome]
    return {"status": status, "msg": message}


def simulate(path):
    logger.info("离线演练，任务结果均为模拟数据")
    try:
        day, users = _read_config(path)
    except (OSError, ValueError, TypeError, RecursionError):
        logger.error("预检查失败，程序终止：请检查离线模拟配置")
        return 2
    logger.info("模拟任务日期: %s", day.isoformat())
    if not users:
        logger.info("离线演练，用户列表为空")
    for index, item in enumerate(users, 1):
        logger.info("开始处理用户: 演练%d", index)
        user = SimpleNamespace(
            tasks=dict.fromkeys(TASK_METHODS, True) | item.get("tasks", {}),
            readtime_task_config=item.get("readtime", False),
        )
        outcomes = item.get("outcomes", {})
        methods = {
            method: partial(_result, outcomes.get(name, "success"))
            for name, method in TASK_METHODS.items()
        }
        client = SimpleNamespace(reset_timeout_state=lambda: None, **methods)
        TaskProcessor(client, user, retry_attempts=1).process_all_tasks(day=day)
    return 0
