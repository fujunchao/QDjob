"""可选手机号登录适配层：所有一次性状态仅保存在当前 Python 进程内。"""

import re
import secrets
import time
from pathlib import Path
from threading import RLock


class PhoneInputError(ValueError):
    """允许直接显示给用户的校验提示。"""


class PhoneUnavailable(RuntimeError):
    """不含底层异常或个人资料的业务提示。"""


class PhoneLoginService:
    """为管理 UI 提供每个浏览器会话隔离的短信流程。"""

    def __init__(self, max_flows=128, ttl=600):
        self._flows = {}
        self._lock = RLock()
        self._max_flows = max_flows
        self._ttl = ttl
        self._last_sent = {}

    @staticmethod
    def available():
        try:
            from core import Login, enctrypt_qidian  # noqa: F401

            # 仅检查依赖和资源位置。打开档案页时不加载个人数据，也不发起登录。
            return (callable(Login.QDLogin_PhoneCode) and callable(Login.get_random_phone)
                    and Path(Login._resource_path("login_data.json")).is_file())
        except (ImportError, AttributeError, OSError):
            return False

    @staticmethod
    def _login_class():
        from core.Login import QDLogin_PhoneCode

        return QDLogin_PhoneCode

    @staticmethod
    def _device(version):
        from core.Login import get_random_phone

        device = get_random_phone()
        app = device.get("app_data")
        if not isinstance(app, dict):
            raise PhoneInputError("设备资料未包含软件版本")
        app.update(version=version["version"], versioncode=version["versioncode"],
                   sdkversion=version["sdkversion"])
        return device

    @staticmethod
    def normalize_phone(phone):
        if not isinstance(phone, str) or not re.fullmatch(r"\+?[0-9() -]{7,24}", phone):
            raise PhoneInputError("请输入有效手机号")
        digits = re.sub(r"\D", "", phone)
        if not 7 <= len(digits) <= 15:
            raise PhoneInputError("请输入有效手机号")
        return ("+" if phone.strip().startswith("+") else "") + digits

    def _purge(self, now):
        for key, flow in list(self._flows.items()):
            if now - flow["created"] > self._ttl or flow["phase"] == "verified":
                del self._flows[key]
        for phone, sent_at in list(self._last_sent.items()):
            if now - sent_at >= 60:
                del self._last_sent[phone]

    def _get(self, browser, flow_id, *, phase=None):
        now = time.monotonic()
        self._purge(now)
        flow = self._flows.get(flow_id) if isinstance(flow_id, str) else None
        if not flow or not secrets.compare_digest(flow["browser"], browser):
            raise PhoneInputError("登录流程已失效，请重新发送验证码")
        if phase and flow["phase"] != phase:
            raise PhoneInputError("请先完成当前短信验证步骤")
        flow["touched"] = now
        return flow

    def _store(self, browser, profile, phone, flow_id, flow):
        now = time.monotonic()
        self._purge(now)
        prior_id = flow_id or self._flows_by_browser(browser)
        if prior_id in self._flows:
            del self._flows[prior_id]
        while len(self._flows) >= self._max_flows:
            oldest = min(self._flows, key=lambda key: self._flows[key]["touched"])
            del self._flows[oldest]
        token = secrets.token_urlsafe(24)
        self._flows[token] = {
            "browser": browser, "profile": profile, "phone": phone,
            "created": now, "touched": now, **flow,
        }
        return token

    def _flows_by_browser(self, browser):
        for key, item in self._flows.items():
            if secrets.compare_digest(item["browser"], browser):
                return key
        return None

    def _retire_browser(self, browser):
        for key, item in list(self._flows.items()):
            if secrets.compare_digest(item["browser"], browser):
                del self._flows[key]

    def send_code(self, browser, profile, phone, version, flow_id="", captcha=None):
        phone = self.normalize_phone(phone)
        with self._lock:
            self._purge(time.monotonic())
            if flow_id:
                flow = self._get(browser, flow_id)
                if flow["profile"] != profile or flow["phone"] != phone:
                    self._retire_browser(browser)
                    raise PhoneInputError("手机号或档案已变更，请重新发送验证码")
                if flow["phase"] == "sent":
                    raise PhoneInputError("验证码已发送，请输入短信验证码")
            else:
                flow = None
            if phone.lstrip("+") in self._last_sent:
                raise PhoneInputError("请等待 60 秒后再重新发送验证码")
            if not self.available():
                raise PhoneUnavailable("手机登录依赖暂不可用，普通档案仍可正常管理")
            device = self._device(version) if flow is None else flow["device"]
            if not isinstance(device, dict) or not device:
                raise PhoneInputError("登录设备资料无效")
            if flow is None:
                login = self._login_class()(phonenum=phone)
                if not login.init_device_info(device):
                    raise PhoneInputError("设备资料未通过登录模块校验")
                session_key = ""
            else:
                login = flow["login"]
                session_key = flow.get("session_key", "")
            captcha = captcha if isinstance(captcha, dict) else {}
            if not isinstance(captcha.get("randstr", ""), str) or not isinstance(captcha.get("ticket", ""), str):
                raise PhoneInputError("图形验证结果无效")
            result, data = login.send_phonecode(
                session_key, captcha.get("randstr", ""), captcha.get("ticket", "")
            )
            if result == "captcha":
                token = self._store(browser, profile, phone, flow_id, {
                    "phase": "captcha", "login": login, "device": device, "session_key": data,
                })
                return {"status": "captcha_required", "flow_id": token}
            if result is not True:
                self._retire_browser(browser)
                raise PhoneUnavailable("短信发送未成功；请稍后重试或在原有入口继续处理")
            token = self._store(browser, profile, phone, flow_id, {
                "phase": "sent", "login": login, "device": device, "session_key": data,
            })
            sent_at = time.monotonic()
            self._flows[token]["sent_at"] = sent_at
            self._flows[token]["attempts"] = 0
            self._last_sent[phone.lstrip("+")] = sent_at
            return {"status": "sent", "flow_id": token}

    def verify_code(self, browser, profile, phone, flow_id, code):
        phone = self.normalize_phone(phone)
        if not isinstance(code, str) or not re.fullmatch(r"[0-9]{4,8}", code):
            raise PhoneInputError("请输入有效短信验证码")
        with self._lock:
            flow = self._get(browser, flow_id, phase="sent")
            if not secrets.compare_digest(flow["phone"], phone) or flow["profile"] != profile:
                self._retire_browser(browser)
                raise PhoneInputError("手机号或档案已变更，请重新发送验证码")
            if time.monotonic() - flow.get("sent_at", 0) > 300:
                self._retire_browser(browser)
                raise PhoneInputError("验证码已过期，请重新发送")
            login = flow["login"]
            if flow.get("attempts", 0) >= 5:
                self._retire_browser(browser)
                raise PhoneInputError("验证码尝试次数过多，请重新开始")
            if not login.check_phonecode(flow["session_key"], code):
                flow["attempts"] = flow.get("attempts", 0) + 1
                if flow["attempts"] >= 5:
                    self._retire_browser(browser)
                    raise PhoneInputError("验证码尝试次数过多，请重新开始")
                raise PhoneInputError("验证码未通过，请检查验证码后重试")
            if not login.login_druidv6():
                self._retire_browser(browser)
                raise PhoneUnavailable("登录尚未完成，未保存登录资料；请在原有入口确认账号状态")
            self._retire_browser(browser)
            return {"status": "verified"}

    def drop_flow(self, browser, flow_id):
        with self._lock:
            self._get(browser, flow_id)
            self._flows.pop(flow_id, None)

    def drop_browser(self, browser):
        with self._lock:
            self._retire_browser(browser)
