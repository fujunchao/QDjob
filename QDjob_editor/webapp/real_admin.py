"""真实执行器管理端：只读执行状态/配置概览 + 验证码视觉接口设置。

本模块只注册管理页面与最小 API，不导入调度器、执行服务、登录或账号模块：
- 不启动定时任务，不提供手动执行/停止/改计划入口；
- 不修改账号、任务开关、cookies 或运行日志；
- 唯一写操作是更新运行目录 config.json 的 captcha_service（验证码识图设置），
  使用原子替换并保留其余字段；视觉 API Key 不回显、留空保持不变。

执行状态来自执行服务发布的单向快照目录（QDJOB_STATUS_DIR），由
runtime.execution_status.read_status 校验、判鲜并过滤私有字段。
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path

from flask import jsonify, redirect, render_template, request, session, url_for

from app_info import VERSION
from core import captcha_settings
from runtime.execution_status import read_status

MAX_BODY = 64 * 1024
CRON_EXPRESSION_MAX = 200


def _format_time(value):
    try:
        return datetime.fromtimestamp(float(value)).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def _safe_username(value):
    name = str(value or "").strip()
    if not name or name in (".", "..") or "/" in name or "\\" in name or "\x00" in name:
        return ""
    return name


def _cron_info(runtime: Path):
    """读取 crontab.txt 的唯一一行计划，并与可选的环境期望值对比。"""
    expected = (os.environ.get("QDJOB_EXPECTED_CRON") or "").strip() or None
    try:
        raw = (runtime / "crontab.txt").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {"available": False, "expression": None, "expected": expected, "matches": None}
    lines = [line.strip() for line in raw.splitlines() if line.strip() and not line.strip().startswith("#")]
    expression = lines[0] if len(lines) == 1 else None
    if expression and len(expression) > CRON_EXPRESSION_MAX:
        expression = None
    available = expression is not None
    matches = (expression == expected) if (available and expected) else None
    return {"available": available, "expression": expression, "expected": expected, "matches": matches}


def register_real_admin(app, get_csrf_token, runtime_dir):
    """注册真实执行器管理端的页面与 API；runtime_dir 为真实执行器运行目录。"""
    runtime = Path(runtime_dir).resolve()
    config_path = runtime / "config.json"
    state_dir = Path(app.config["WORKDIR"]).resolve()
    status_dir = os.environ.get("QDJOB_STATUS_DIR") or ""

    def ok(data=None, message=""):
        return jsonify({"ok": True, "message": message, "data": data})

    def error(message, status=400):
        return jsonify({"ok": False, "message": message, "data": None}), status

    def read_config():
        """返回 (配置对象 | None, 错误说明 | None)。只做只读解析，不触碰密钥输出。"""
        try:
            cfg = captcha_settings.load_config_file(str(config_path))
        except ValueError as exc:
            return None, str(exc)
        if cfg is None:
            return None, "运行配置 config.json 不存在"
        return cfg, None

    @app.get("/login")
    def page_login():
        if session.get("auth"):
            return redirect(url_for("page_real_admin"))
        return render_template("login.html", realadmin_mode=True)

    @app.get("/")
    def page_real_admin():
        get_csrf_token()
        return render_template("real_admin.html", active="overview")

    @app.get("/api/health")
    def health():
        return jsonify({
            "ok": True,
            "message": "",
            "data": {
                "app": "qdjob-real-admin",
                "version": VERSION,
                "scheduler": False,
                "manual_execution": False,
            },
        })

    @app.errorhandler(413)
    def too_large(_exc):
        return error("请求内容不能超过 64 KiB", 413)

    @app.get("/api/overview")
    def overview():
        status = read_status(status_dir, include_observed=True) if status_dir else {"availability": "disabled"}
        info = {
            "exists": False, "valid": False, "error": None, "updated_at": None,
            "writable": False, "user_count": 0, "enabled_task_count": 0, "task_count": 0,
            "users": [],
        }
        cfg, cfg_error = read_config()
        try:
            stat = config_path.stat()
            info["exists"] = config_path.is_file() and not config_path.is_symlink()
            info["updated_at"] = stat.st_mtime
        except OSError:
            stat = None
        if cfg is None:
            info["error"] = cfg_error
        else:
            info["valid"] = True
            try:
                info["writable"] = bool(
                    stat is not None and os.access(config_path, os.W_OK) and os.access(runtime, os.W_OK)
                )
            except OSError:
                info["writable"] = False
            users = []
            raw_users = cfg.get("users")
            for item in raw_users if isinstance(raw_users, list) else []:
                if not isinstance(item, dict):
                    continue
                username = _safe_username(item.get("username"))
                tasks = item.get("tasks") if isinstance(item.get("tasks"), dict) else {}
                users.append({
                    "username": username,
                    "enabled_tasks": sum(1 for value in tasks.values() if value is True),
                    "total_tasks": len(tasks),
                    "cookies": bool(username) and (runtime / "cookies" / f"{username}.json").is_file(),
                })
            info["users"] = users
            info["user_count"] = len(users)
            info["enabled_task_count"] = sum(user["enabled_tasks"] for user in users)
            info["task_count"] = sum(user["total_tasks"] for user in users)
        return ok({
            "now": time.time(),
            "execution": status,
            "config": info,
            "cron": _cron_info(runtime),
            "scheduler": False,
            "manual_execution": False,
        })

    @app.get("/api/captcha-settings")
    def captcha_get():
        cfg, cfg_error = read_config()
        if cfg is None:
            return error(cfg_error or "运行配置不可用", 503)
        return ok(captcha_settings.settings_view(cfg))

    @app.put("/api/captcha-settings")
    def captcha_put():
        if not request.is_json:
            return error("请求内容必须为 JSON 对象")
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return error("请求格式错误")
        cfg, cfg_error = read_config()
        if cfg is None:
            return error(cfg_error or "运行配置不可用", 503)
        try:
            updated = captcha_settings.apply_settings(cfg, payload)
        except ValueError as exc:
            return error(str(exc), 400)
        try:
            # 只替换 captcha_service，其余字段原样保留；原子写回运行目录 config.json。
            captcha_settings.write_config_file(str(config_path), updated)
        except OSError:
            return error("无法写入运行配置 config.json，请检查挂载与文件权限", 500)
        return ok(captcha_settings.settings_view(updated), "验证码设置已保存")
