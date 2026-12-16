"""真实执行器与管理端并发更新运行配置的回归。"""

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

from core import captcha_settings
_QDJOB_MODULE_DIR = str(Path(__file__).resolve().parents[1] / "QDjob")
sys.path.append(_QDJOB_MODULE_DIR)
from QDjob.QDjob import ConfigManager
sys.path.remove(_QDJOB_MODULE_DIR)


def test_captcha_settings_and_cookie_refresh_updates_do_not_overwrite_each_other(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    config_path = Path("config.json")
    initial = {
        "users": [{"username": "alice", "last_cookies_refresh_time": "before"}],
        "captcha_service": {"vision_base": "", "vision_model": "", "vision_timeout": 90, "vision_key": ""},
    }
    config_path.write_text(json.dumps(initial), encoding="utf-8")
    manager = object.__new__(ConfigManager)
    manager.config = initial
    manager.users = [SimpleNamespace(username="alice", last_cookies_refresh_time="before")]

    def refresh_cookies_time():
        for index in range(40):
            assert manager.update_last_refresh_time("alice", f"refresh-{index}")

    def save_vision_settings():
        for index in range(40):
            latest = captcha_settings.load_config_file(str(config_path))
            updated = captcha_settings.apply_settings(latest, {
                "vision_base": "https://vision.example/v1",
                "vision_model": f"model-{index}",
                "vision_timeout": 120,
            })
            captcha_settings.write_config_file(str(config_path), updated)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(refresh_cookies_time), pool.submit(save_vision_settings)]
        for future in futures:
            future.result()

    final = json.loads(config_path.read_text(encoding="utf-8"))
    assert final["users"][0]["last_cookies_refresh_time"].startswith("refresh-")
    assert final["captcha_service"]["vision_model"].startswith("model-")
    assert final["captcha_service"]["vision_base"] == "https://vision.example/v1"
