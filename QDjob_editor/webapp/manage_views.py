"""独立管理页面，仅开放普通配置、备份恢复及可选的交互式登录。"""

import json
import os
import secrets

from flask import jsonify, redirect, render_template, request, session, url_for

from core import web_config as wc
from core.profiles import ProfileStore, unique_object
from webapp.phone_login import PhoneInputError, PhoneLoginService, PhoneUnavailable


def register_manage(app, get_csrf_token, phone_service=None):
    store = ProfileStore(app.config["WORKDIR"], simulation_dir=os.environ.get("QDJOB_SIMULATION_DIR"))

    def ok(data, message=""):
        return jsonify(ok=True, message=message, data=data)

    def error(message, status=400):
        return jsonify(ok=False, message=message, data=None), status

    @app.errorhandler(ValueError)
    def invalid_request(exc):
        if isinstance(exc, UnicodeError):
            return error("请求内容必须为有效 UTF-8 文本")
        return error(str(exc))

    @app.errorhandler(OSError)
    def failed_storage(_exc):
        return error("无法读写管理目录，请检查权限和磁盘空间", 500)

    @app.errorhandler(413)
    def too_large(_exc):
        return error("请求内容不能超过 64 KiB", 413)

    def body():
        if not request.is_json:
            raise ValueError("请求内容必须为 JSON 对象")
        try:
            value = json.loads(request.get_data().decode("utf-8"), object_pairs_hook=unique_object)
        except (json.JSONDecodeError, RecursionError):
            raise ValueError("请求内容不是有效 JSON") from None
        if not isinstance(value, dict):
            raise ValueError("请求内容必须为 JSON 对象")
        return value

    def browser_key():
        key = session.get("manage_browser")
        if not isinstance(key, str) or len(key) != 48:
            key = secrets.token_urlsafe(36)
            session["manage_browser"] = key
        return key

    def phone_available():
        try:
            return bool(phone_service and phone_service.available())
        except Exception:
            # 独立组件初始化失败时，普通档案页仍可使用。
            return False

    def phone_call(operation, *args):
        if not phone_service:
            raise PhoneUnavailable("手机登录依赖暂不可用，普通档案仍可正常管理")
        try:
            return getattr(phone_service, operation)(browser_key(), *args)
        except (PhoneInputError, PhoneUnavailable):
            raise
        except Exception:
            # 第三方模块可能在异常中带有个人资料，不将原文写入响应或日志。
            raise PhoneUnavailable("手机登录服务暂不可用，请稍后重试") from None

    @app.errorhandler(PhoneUnavailable)
    def unavailable(exc):
        return error(str(exc), 503)

    def version_pair(value):
        if value is None:
            return None
        if not isinstance(value, dict) or set(value) != {"version", "versioncode"}:
            raise ValueError("请同时选择软件版本与版本编号")
        return value["version"], value["versioncode"]

    @app.get("/api/manage/state")
    def read_state():
        profiles, versions = store.snapshot()
        tasks = {row["name"]: row.pop("tasks") for row in profiles}
        return ok({
            "profiles": profiles, "tasks": tasks, "task_names": wc.default_tasks(), "versions": versions,
            "login_available": phone_available(), "scheduler": False, "max_users": wc.MAX_USERS,
            "can_restore": store.can_restore(),
            "simulation_export": store.simulation_file is not None,
        })

    @app.get("/")
    def page_manage():
        get_csrf_token()
        return render_template("manage.html", max_users=wc.MAX_USERS)

    @app.get("/login")
    def page_login():
        get_csrf_token()
        if session.get("auth"):
            return redirect(url_for("page_manage"))
        return render_template("login.html", manage_mode=True)

    @app.get("/api/health")
    def health():
        return ok({"app": "qdjob-manage", "read_only": False, "scheduler": False})

    @app.get("/api/manage/export")
    def export_data():
        profiles, versions = store.snapshot()
        payload = {
            "schema": 1, "profiles": profiles,
            "versions": [row for row in versions if row["source"] != "builtin"],
        }
        return app.response_class(
            json.dumps(payload, ensure_ascii=False, indent=2), mimetype="application/json",
            headers={"Content-Disposition": "attachment; filename=qdjob-manage.json"},
        )

    @app.post("/api/manage/restore")
    def restore_data():
        store.restore(body())
        return ok(None, "档案、任务开关和本地版本已恢复"), 201

    @app.post("/api/manage/profiles")
    def create_profile():
        data = body()
        if set(data) - {"name", "note", "version", "tasks"}:
            return error("不支持的档案字段")
        saved = store.save_profile(
            data.get("name"), note=data.get("note", ""), version=version_pair(data.get("version")),
            tasks=data.get("tasks", ...), create=True, limit=wc.MAX_USERS,
        )
        return ok(saved, "档案已保存"), 201

    @app.put("/api/manage/profiles/<path:name>")
    def update_profile(name):
        data = body()
        if not data or set(data) - {"note", "version"}:
            return error("请提供普通备注或软件版本")
        pair = version_pair(data["version"]) if "version" in data else ...
        return ok(store.save_profile(name, note=data.get("note"), version=pair, create=False))

    @app.delete("/api/manage/profiles/<path:name>")
    def delete_profile(name):
        store.delete_profile(name)
        return ok(None, "档案已删除")

    @app.put("/api/manage/profiles/<path:name>/tasks")
    def update_tasks(name):
        data = body()
        if set(data) != {"tasks"}:
            return error("请求仅支持 tasks 字段")
        return ok(store.save_tasks(name, data["tasks"]), "任务开关已保存")

    @app.post("/api/manage/versions")
    def save_version():
        data = body()
        if set(data) != {"version", "versioncode", "sdkversion"}:
            return error("版本字段无效")
        store.save_version(data["version"], data["versioncode"], data["sdkversion"])
        return ok(store.versions(), "本地版本已保存"), 201

    @app.delete("/api/manage/versions")
    def delete_version():
        store.delete_version(request.args.get("version", ""), request.args.get("versioncode", ""))
        return ok(store.versions(), "本地版本已删除")

    @app.post("/api/manage/phone/send-code")
    def send_code():
        data = body()
        if set(data) - {"profile", "phone", "flow_id", "captcha"}:
            return error("短信请求包含不支持的字段")
        profiles, versions = store.snapshot()
        profile = next((row for row in profiles if row["name"] == data.get("profile")), None)
        if not profile:
            return error("请选择已保存的档案")
        phone = PhoneLoginService.normalize_phone(data.get("phone"))
        pair = version_pair(profile["version"])
        version = next((row for row in versions if (row["version"], row["versioncode"]) == pair), None)
        if not version:
            return error("请先为档案选择有效的软件版本")
        selected = {key: version[key] for key in ("version", "versioncode", "sdkversion")}
        result = phone_call("send_code", profile["name"], phone, selected, data.get("flow_id", ""), data.get("captcha"))
        return ok(result, "请先完成图形验证" if result["status"] == "captcha_required" else "短信已发送")

    @app.post("/api/manage/phone/cancel")
    def cancel_phone_flow():
        data = body()
        if set(data) != {"flow_id"}:
            return error("登录流程字段无效")
        phone_call("drop_flow", data["flow_id"])
        return ok(None)

    @app.post("/api/manage/phone/verify")
    def verify_code():
        data = body()
        if set(data) != {"profile", "phone", "flow_id", "code"}:
            return error("短信验证字段无效")
        result = phone_call("verify_code", data["profile"], data["phone"], data["flow_id"], data["code"])
        return ok(result, "短信验证完成")
