"""手机验证码流程以虚构登录客户端测试；不发送短信或网络请求。"""


import pytest

from webapp.phone_login import PhoneLoginService


class FakeLogin:
    instances = []

    def __init__(self, phonenum=None):
        self.phone = phonenum
        self.calls = []
        self.instances.append(self)

    def init_device_info(self, device):
        self.device = device
        return bool(device)

    def send_phonecode(self, session_key="", randstr="", ticket=""):
        self.calls.append((session_key, randstr, ticket))
        if not session_key:
            return "captcha", "private-upstream-key"
        if randstr == "human-result" and ticket == "human-ticket":
            return True, "private-upstream-key"
        return False, "private upstream diagnostic"

    def check_phonecode(self, session_key, code):
        self.calls.append((session_key, code))
        return code == "123456"

    def login_druidv6(self):
        return True


@pytest.fixture
def service(monkeypatch):
    FakeLogin.instances = []
    monkeypatch.setattr(PhoneLoginService, "available", staticmethod(lambda: True))
    monkeypatch.setattr(PhoneLoginService, "_login_class", staticmethod(lambda: FakeLogin))
    monkeypatch.setattr(PhoneLoginService, "_device", staticmethod(lambda version: {"app_data": version}))
    return PhoneLoginService()


def selected_version():
    return {"version": "7.9.420", "versioncode": "1656", "sdkversion": "401"}


def test_captcha_sms_and_verification_are_a_scoped_temporary_flow(service):
    started = service.send_code("browser-a", "档案甲", "13800138000", selected_version())
    assert started["status"] == "captcha_required"
    assert "session_key" not in started
    assert started["flow_id"] != "private-upstream-key"
    assert "private" not in str(started)

    sent = service.send_code(
        "browser-a", "档案甲", "13800138000", selected_version(), started["flow_id"],
        {"randstr": "human-result", "ticket": "human-ticket"},
    )
    assert sent["status"] == "sent"
    assert "private" not in str(sent)
    with pytest.raises(ValueError, match="已发送"):
        service.send_code("browser-a", "档案甲", "13800138000", selected_version(), sent["flow_id"])
    with pytest.raises(ValueError, match="失效"):
        service.verify_code("browser-b", "档案甲", "13800138000", sent["flow_id"], "123456")
    assert service.verify_code("browser-a", "档案甲", "13800138000", sent["flow_id"], "123456") == {
        "status": "verified",
    }
    assert not service._flows
    assert len(FakeLogin.instances) == 1
    assert FakeLogin.instances[0].device["app_data"] == selected_version()


def test_refused_captcha_never_falls_back_and_bad_sms_codes_are_bounded(service):
    started = service.send_code("browser-a", "档案甲", "13800138000", selected_version())
    with pytest.raises(RuntimeError, match="短信发送未成功"):
        service.send_code(
            "browser-a", "档案甲", "13800138000", selected_version(), started["flow_id"],
            {"randstr": "", "ticket": ""},
        )
    assert not service._flows
    assert "private upstream diagnostic" not in FakeLogin.instances[0].calls.__repr__()

    started = service.send_code("browser-a", "档案甲", "13800138000", selected_version())
    sent = service.send_code(
        "browser-a", "档案甲", "13800138000", selected_version(), started["flow_id"],
        {"randstr": "human-result", "ticket": "human-ticket"},
    )
    login = FakeLogin.instances[-1]
    for _ in range(4):
        with pytest.raises(ValueError, match="未通过"):
            service.verify_code("browser-a", "档案甲", "13800138000", sent["flow_id"], "000000")
    with pytest.raises(ValueError, match="尝试次数过多"):
        service.verify_code("browser-a", "档案甲", "13800138000", sent["flow_id"], "000000")
    assert "123456" not in repr(login.calls)
    assert not service._flows


def test_phone_change_expiry_and_logout_clear_temporary_flow(service, monkeypatch):
    started = service.send_code("browser-a", "档案甲", "13800138000", selected_version())
    with pytest.raises(ValueError, match="重新发送"):
        service.send_code(
            "browser-a", "档案乙", "13800138000", selected_version(), started["flow_id"],
            {"randstr": "human-result", "ticket": "human-ticket"},
        )
    assert not service._flows

    started = service.send_code("browser-a", "档案甲", "13800138000", selected_version())
    sent = service.send_code(
        "browser-a", "档案甲", "13800138000", selected_version(), started["flow_id"],
        {"randstr": "human-result", "ticket": "human-ticket"},
    )
    expired_at = service._flows[sent["flow_id"]]["sent_at"] + 301
    monkeypatch.setattr("webapp.phone_login.time.monotonic", lambda: expired_at)
    with pytest.raises(ValueError, match="过期"):
        service.verify_code("browser-a", "档案甲", "13800138000", sent["flow_id"], "123456")
    assert not service._flows

    started = service.send_code("browser-a", "档案甲", "13900139000", selected_version())
    service.drop_browser("browser-a")
    assert not service._flows
    with pytest.raises(ValueError, match="失效"):
        service.send_code(
            "browser-a", "档案甲", "13900139000", selected_version(), started["flow_id"],
            {"randstr": "human-result", "ticket": "human-ticket"},
        )


def test_sms_cooldown_expires_without_other_activity_and_survives_logout(service, monkeypatch):
    now = 10.0
    monkeypatch.setattr("webapp.phone_login.time.monotonic", lambda: now)
    start = service.send_code("browser-a", "甲", "13800138000", selected_version())
    service.send_code("browser-a", "甲", "13800138000", selected_version(), start["flow_id"],
                      {"randstr": "human-result", "ticket": "human-ticket"})
    service.drop_browser("browser-a")
    now += 59
    with pytest.raises(ValueError, match="60 秒"):
        service.send_code("browser-b", "乙", "138 0013 8000", selected_version())
    now += 1
    assert service.send_code("browser-b", "乙", "13800138000", selected_version())["status"] == "captcha_required"
