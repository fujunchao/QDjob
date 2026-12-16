"""
定时调度器（进程内调度）。

设计：定时完全由 WebUI 进程自身负责——
    只要程序在后台运行，就会按计划执行；程序退出即停止。
Windows / Linux / Docker / 源码运行 **行为一致**，不再使用 schtasks / 用户 crontab。

- 时间表达式统一保存在工作目录的 `crontab.txt`
- 支持标准 5 字段 cron：`*`、`a-b`、`a,b`、`*/n`、`a/n`
"""

import datetime
import os
import platform
import threading

from core import web_config as wc

from runtime import cron_manager, lifecycle, run_manager, webui_log
from runtime.cron_rules import DISABLE_MARK, match_cron

SYSTEM = platform.system()
CHECK_INTERVAL = 20  # 秒，检查一次是否到点（保证同一分钟内必被命中）


# ==================== 环境信息（仅用于展示）====================
def detect_environment():
    source = not run_manager.is_compiled()
    docker = lifecycle.is_docker()
    if docker:
        mode, label = "docker", "Docker 容器"
    elif source:
        mode, label = "source", "源码运行"
    elif SYSTEM == "Windows":
        mode, label = "windows", "Windows"
    elif SYSTEM == "Linux":
        mode, label = "linux", "Linux"
    else:
        mode, label = "other", SYSTEM or "未知系统"
    return {"os": SYSTEM, "docker": docker, "source": source, "mode": mode, "label": label}


# ==================== 表达式 / 开关 ====================
def _write_expression(expr):
    with open(cron_manager.crontab_path(), "w", encoding="utf-8", newline="\n") as f:
        f.write(expr.strip() + "\n")


def _disable_mark_path():
    return os.path.join(wc.get_workdir(), DISABLE_MARK)


def is_disabled():
    return os.path.exists(_disable_mark_path())


def _set_disabled(disabled):
    path = _disable_mark_path()
    if disabled:
        with open(path, "w", encoding="utf-8") as f:
            f.write("disabled\n")
    elif os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


# ==================== 进程内调度器 ====================
class _Scheduler:
    def __init__(self):
        self._thread = None
        self._stop = threading.Event()
        self._last_key = None

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="qdjob-scheduler", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def is_running(self):
        return bool(self._thread and self._thread.is_alive())

    def _loop(self):
        log = webui_log.get_logger()
        while not self._stop.is_set():
            try:
                if not is_disabled():
                    expr = cron_manager.read_crontab()
                    now = datetime.datetime.now()
                    key = now.strftime("%Y-%m-%d %H:%M")
                    if key != self._last_key and match_cron(expr, now):
                        self._last_key = key
                        log.info("定时任务触发：cron=%s", expr)
                        ok, message = run_manager.run_qdjob_blocking(src="定时")
                        if ok:
                            log.info("定时任务完成：%s", message)
                        else:
                            log.warning("定时任务失败：%s", message)
            except Exception:
                log.exception("定时调度线程异常（已忽略并继续运行）")
            self._stop.wait(CHECK_INTERVAL)


SCHEDULER = _Scheduler()


def start_auto_scheduler():
    """启动时调用：启动进程内调度线程。"""
    SCHEDULER.start()
    try:
        webui_log.get_logger().info("进程内定时调度已启动")
    except Exception:  # noqa: BLE001, S110 - 日志不可用时仍需返回调度状态
        pass
    return detect_environment()


# ==================== 对外接口 ====================
def apply(expr):
    """保存表达式并启用进程内定时。返回 (ok, message)。"""
    ok, result = cron_manager.validate_cron(expr)
    if not ok:
        return False, result
    _write_expression(result)
    _set_disabled(False)
    SCHEDULER.start()
    return True, "定时方案已保存（程序运行期间按计划执行）"


def remove():
    """停止定时执行。返回 (ok, message)。"""
    _set_disabled(True)
    return True, "已停止定时执行"


def status():
    """返回当前环境与定时方案状态（供页面展示）。"""
    env = detect_environment()
    cmd = run_manager.find_qdjob_command()
    info = dict(env)
    info.update({
        "expression": cron_manager.read_crontab(),
        "qdjob_command": run_manager.describe_qdjob_command(cmd),
        "qdjob_found": bool(cmd),
        "workdir": wc.get_workdir(),
        "disabled": is_disabled(),
        "running": SCHEDULER.is_running(),
        "managed": "进程内调度",
        "detail": "只要程序在后台运行就会按计划执行；程序退出则停止",
    })
    return info
