"""本地验证码 sidecar 接入回归（模拟网络，不启动 sidecar）。"""

import sys
import importlib
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload)

    def json(self):
        return self.payload


@pytest.fixture
def captcha(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    qdjob_dir = str(ROOT / "QDjob")
    if qdjob_dir not in sys.path:
        sys.path.insert(0, qdjob_dir)
    sys.modules.pop("Captcha", None)
    module = importlib.import_module("Captcha")
    yield module
    sys.modules.pop("Captcha", None)


def test_tcap_base_defaults_to_local_and_can_be_overridden(captcha, monkeypatch):
    monkeypatch.delenv("QDJOB_TCAP_BASE", raising=False)
    assert captcha._tcap_base() == "https://127.0.0.1"
    monkeypatch.setenv("QDJOB_TCAP_BASE", "https://tcap.internal:9443/")
    assert captcha._tcap_base() == "https://tcap.internal:9443"


def test_pow_request_goes_to_local_base_without_tokenid(captcha, monkeypatch):
    monkeypatch.setenv("QDJOB_TCAP_BASE", "https://tcap.internal:9443/")
    calls = []

    def fake_post(url, data=None, timeout=None, **kwargs):
        calls.append((url, data))
        return FakeResponse({"code": 0, "data": {"pow_answer": "p", "pow_calc_time": 1}})

    monkeypatch.setattr(captcha.requests, "post", fake_post)
    res = captcha.get_pow_params(None, "prefix", "md5")
    assert calls[0][0] == "https://tcap.internal:9443/gettxpower"
    assert calls[0][1]["tokenid"] == ""
    assert res["data"]["pow_answer"] == "p"


def test_check_user_status_checks_local_healthz(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    from core import utils as core_utils
    calls = []

    def fake_get(url, timeout=None):
        calls.append(url)
        return FakeResponse({"ok": True, "ts": 1})

    monkeypatch.setattr(core_utils.requests, "get", fake_get)
    monkeypatch.setenv("QDJOB_TCAP_BASE", "https://tcap.internal:9443/")
    assert core_utils.check_user_status("legacy-token", "captcha") == {"ok": True, "ts": 1}
    assert calls == ["https://tcap.internal:9443/healthz"]


def test_qdjob_no_longer_skips_captcha_without_tokenid():
    src = (ROOT / "QDjob" / "QDjob.py").read_text(encoding="utf-8")
    assert "if not self.tokenid" not in src
    assert "未设置tokenid" not in src


def test_about_meta_has_no_purchase_link():
    from app_info import meta_dict
    meta = meta_dict()
    assert "xianyu" not in meta
    assert "captcha_notice" in meta
    assert "goofish.com" not in str(meta)
    assert "shop.janiquiz" not in str(meta)

def test_web_service_check_status_uses_local_health(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    from webapp import web_service
    monkeypatch.setattr(web_service, "get_context", lambda u: (None, {"username": u}, None, None, None))
    monkeypatch.setattr(web_service, "check_user_status", lambda: {"ok": True, "ts": 1})
    res = web_service.do_check_user_status("demo")
    assert res["ok"] is True
    assert res["message"] == "本地验证码服务正常"
    assert res["data"] == {"ok": True}

def test_captcha_settings_roundtrip_masks_key_and_keeps_blank(monkeypatch, tmp_path):
    from core import web_config as wc
    from webapp import web_service

    monkeypatch.setattr(wc, "get_workdir", lambda: str(tmp_path))
    assert web_service.get_captcha_settings() == {
        "vision_base": "", "vision_model": "", "vision_timeout": 150, "vision_key_set": False,
    }
    saved = web_service.save_captcha_settings({
        "vision_base": "https://vision.example.invalid/v1/",
        "vision_model": "example-model",
        "vision_timeout": 120,
        "vision_key": "unit-secret",
    })
    assert saved["ok"] is True
    assert saved["data"]["vision_base"] == "https://vision.example.invalid/v1"
    assert saved["data"]["vision_key_set"] is True
    assert "unit-secret" not in str(saved)
    raw = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert raw["captcha_service"]["vision_key"] == "unit-secret"

    # 留空保存保持旧密钥；修改模型和超时。
    again = web_service.save_captcha_settings({
        "vision_base": "https://vision.example.invalid/v1",
        "vision_model": "example-model-2",
        "vision_timeout": 90,
    })
    assert again["ok"] is True
    raw = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert raw["captcha_service"]["vision_key"] == "unit-secret"
    assert raw["captcha_service"]["vision_model"] == "example-model-2"

    bad = web_service.save_captcha_settings({"vision_base": "ftp://bad", "vision_model": "m"})
    assert bad["ok"] is False
    cleared = web_service.save_captcha_settings({
        "vision_base": "", "vision_model": "", "vision_timeout": 90, "clear_vision_key": True,
    })
    assert cleared["ok"] is True and cleared["data"]["vision_key_set"] is False
