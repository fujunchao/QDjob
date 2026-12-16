"""真实执行器管理端（realadmin）回归：口令、权限、概览与验证码设置。"""

import json
import os
import time
from pathlib import Path

import pytest

from webapp.web_editor import create_app

PASSWORD = "test-only-admin-password"
OLD_KEY = "KEEP-OLD-KEY-MARKER"
NEW_KEY = "NEW-KEY-MARKER"
SENSITIVE = ("KEEP-OLD-KEY-MARKER", "COOKIE-SECRET-MARKER", "tokenid-secret-marker", "UA-SECRET", "EXTRA-MARKER")


def setup_env(tmp_path, *, config=True, snapshot=True):
    runtime = tmp_path / "runtime"
    (runtime / "cookies").mkdir(parents=True)
    if config:
        cfg = {
            "default_user_agent": "UA-SECRET",
            "extra_top": "EXTRA-MARKER",
            "users": [
                {"username": "alice", "tokenid": "tokenid-secret-marker",
                 "tasks": {"签到任务": True, "章节卡任务": True, "游戏中心任务": False}},
                {"username": "bob", "tokenid": "tokenid-secret-marker",
                 "tasks": {"签到任务": True, "激励碎片任务": True, "广告加点任务": True, "游戏中心任务": False}},
            ],
            "captcha_service": {
                "vision_base": "https://vision.invalid/v1",
                "vision_model": "model-old",
                "vision_timeout": 150,
                "vision_key": OLD_KEY,
            },
        }
        (runtime / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    (runtime / "cookies" / "alice.json").write_text('{"cookie": "COOKIE-SECRET-MARKER"}', encoding="utf-8")
    (runtime / "crontab.txt").write_text("23 8 * * *\n", encoding="utf-8")
    status = tmp_path / "status"
    status.mkdir()
    if snapshot:
        (status / "execution.json").write_text(json.dumps({
            "observed": time.time(), "mode": "executable", "state": "active", "batch": "closed",
            "exit_code": 0,
            "runner": {"kind": "candidate", "version": "v1.4.5-secondary-check", "artifact_sha256": "a" * 64},
        }), encoding="utf-8")
    return runtime, status, tmp_path / "admin"


def make_client(monkeypatch, runtime, status, admin, *, password=PASSWORD, expected="23 8 * * *"):
    monkeypatch.setenv("QDJOB_STATUS_DIR", str(status))
    if expected is None:
        monkeypatch.delenv("QDJOB_EXPECTED_CRON", raising=False)
    else:
        monkeypatch.setenv("QDJOB_EXPECTED_CRON", expected)
    app = create_app(workdir=str(admin), password=password, mode="realadmin", runtime_dir=str(runtime))
    app.testing = True
    return app.test_client(), app


def login(client, password=PASSWORD):
    response = client.post("/api/auth/login", json={"password": password})
    assert response.status_code == 200, response.get_data(as_text=True)
    return {"X-CSRF-Token": response.json["data"]["csrf_token"]}


def test_realadmin_requires_password_and_separate_directories(tmp_path, monkeypatch):
    monkeypatch.delenv("QDJOB_REALADMIN_PASSWORD", raising=False)
    monkeypatch.delenv("QDJOB_WEBUI_PASSWORD", raising=False)
    runtime, _status, _admin = setup_env(tmp_path)
    with pytest.raises(ValueError, match="口令"):
        create_app(workdir=str(tmp_path / "nopass"), mode="realadmin", runtime_dir=str(runtime))
    with pytest.raises(ValueError, match="运行目录"):
        create_app(workdir=str(tmp_path / "badrt"), password=PASSWORD, mode="realadmin",
                   runtime_dir=str(tmp_path / "missing"))
    with pytest.raises(ValueError, match="独立"):
        create_app(workdir=str(runtime), password=PASSWORD, mode="realadmin", runtime_dir=str(runtime))
    with pytest.raises(ValueError, match="独立"):
        create_app(workdir=str(runtime / "admin"), password=PASSWORD, mode="realadmin", runtime_dir=str(runtime))
    dirty = tmp_path / "dirty"
    dirty.mkdir()
    (dirty / "config.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="独立工作目录"):
        create_app(workdir=str(dirty), password=PASSWORD, mode="realadmin", runtime_dir=str(runtime))
    assert not list((runtime / "admin").glob("*")) if (runtime / "admin").exists() else True
    client, app = make_client(monkeypatch, runtime, tmp_path / "status", tmp_path / "admin")
    assert app.config["APP_MODE"] == "realadmin"
    assert app.config["SESSION_COOKIE_NAME"] == "qdjob_realadmin_session"
    assert app.config["MAX_CONTENT_LENGTH"] == 64 * 1024
    assert app.config["SESSION_COOKIE_SECURE"] is True
    if os.name == "posix":
        assert app.config["SECRET_KEY"] == (tmp_path / "admin" / ".webui_secret_key").read_text().strip()
        assert (tmp_path / "admin").stat().st_mode & 0o777 == 0o700
        assert (tmp_path / "admin" / ".webui_secret_key").stat().st_mode & 0o777 == 0o600


def test_realadmin_is_not_editor_and_has_no_scheduler_or_execution_routes(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("realadmin 模式尝试启动调度或执行任务")

    monkeypatch.setattr("runtime.scheduler.start_auto_scheduler", forbidden)
    monkeypatch.setattr("runtime.run_manager.run_qdjob", forbidden)
    runtime, status, admin = setup_env(tmp_path)
    client, _app = make_client(monkeypatch, runtime, status, admin)

    assert client.get("/api/health").status_code == 200
    health = client.get("/api/health").json["data"]
    assert health["app"] == "qdjob-real-admin"
    assert health["scheduler"] is False and health["manual_execution"] is False
    assert client.get("/api/overview").status_code == 401
    assert client.get("/api/captcha-settings").status_code == 401
    assert client.get("/").status_code == 302
    assert client.get("/login").status_code == 200
    assert "真实执行器管理端" in client.get("/login").get_data(as_text=True)
    assert client.post("/api/auth/login", json={"password": "wrong"}).status_code == 401

    headers = login(client)
    page = client.get("/")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert "真实执行器管理" in html
    for marker in ('id="overview"', 'id="captcha-form"', 'id="cs-save"', 'real_admin.css'):
        assert marker in html, marker
    assert "no-store" in page.headers.get("Cache-Control", "")

    for method, path in [
        ("POST", "/api/run/manual"), ("PUT", "/api/run/schedule"), ("DELETE", "/api/run/schedule"),
        ("POST", "/api/update/start"), ("PUT", "/api/config"), ("PUT", "/api/versions"),
        ("DELETE", "/api/versions"), ("POST", "/api/profiles"), ("POST", "/api/instance/restart"),
        ("GET", "/api/logs"), ("GET", "/api/runs"), ("GET", "/api/execution-status"),
        ("POST", "/api/manage/state"), ("GET", "/api/auth/settings"),
    ]:
        result = client.open(path, method=method, json={}, headers=headers)
        assert result.status_code in (403, 404, 405), (path, result.status_code)
    assert client.get("/static/real_admin.css").status_code == 200
    assert client.get("/static/real_admin.js").status_code == 404
    assert not (admin / "crontab.txt").exists() and not (admin / "config.json").exists()
    assert client.post("/api/auth/logout", headers=headers).status_code == 200
    assert client.get("/api/overview").status_code == 401


def test_realadmin_login_rate_limit_blocks_repeated_password_guesses(tmp_path, monkeypatch):
    runtime, status, admin = setup_env(tmp_path)
    client, _app = make_client(monkeypatch, runtime, status, admin)

    for _ in range(4):
        assert client.post("/api/auth/login", json={"password": "wrong"}).status_code == 401
    limited = client.post("/api/auth/login", json={"password": "wrong"})
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) > 0
    assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 429


def test_realadmin_rejects_short_environment_password(tmp_path, monkeypatch):
    runtime, _status, admin = setup_env(tmp_path)
    monkeypatch.setenv("QDJOB_REALADMIN_PASSWORD", "short")

    with pytest.raises(ValueError, match="至少 12 位"):
        create_app(workdir=str(admin), mode="realadmin", runtime_dir=str(runtime))


def test_realadmin_overview_reads_status_and_config_without_secrets(tmp_path, monkeypatch):
    runtime, status, admin = setup_env(tmp_path)
    client, _app = make_client(monkeypatch, runtime, status, admin)
    headers = login(client)

    response = client.get("/api/overview", headers=headers)
    assert response.status_code == 200
    payload = response.json
    assert payload["ok"] is True
    data = payload["data"]
    assert data["scheduler"] is False and data["manual_execution"] is False
    assert data["execution"] == {
        "availability": "fresh", "mode": "executable", "state": "active", "batch": "closed",
        "exit_code": 0, "observed": data["execution"]["observed"],
        "runner": {"kind": "candidate", "version": "v1.4.5-secondary-check", "artifact_sha256": "a" * 64},
    }
    assert isinstance(data["execution"]["observed"], (int, float))
    assert abs(data["execution"]["observed"] - data["now"]) < 30
    cfg = data["config"]
    assert cfg["exists"] is True and cfg["valid"] is True and cfg["error"] is None
    assert cfg["user_count"] == 2 and cfg["enabled_task_count"] == 5 and cfg["task_count"] == 7
    assert cfg["writable"] is True
    assert cfg["users"] == [
        {"username": "alice", "enabled_tasks": 2, "total_tasks": 3, "cookies": True},
        {"username": "bob", "enabled_tasks": 3, "total_tasks": 4, "cookies": False},
    ]
    assert cfg["updated_at"] and isinstance(cfg["updated_at"], (int, float))
    assert data["cron"] == {"available": True, "expression": "23 8 * * *",
                            "expected": "23 8 * * *", "matches": True}
    text = json.dumps(payload, ensure_ascii=False)
    for marker in SENSITIVE:
        assert marker not in text, marker

    settings = client.get("/api/captcha-settings", headers=headers).json
    assert settings["ok"] is True and settings["data"] == {
        "vision_base": "https://vision.invalid/v1", "vision_model": "model-old",
        "vision_timeout": 150, "vision_key_set": True,
    }
    assert OLD_KEY not in json.dumps(settings)
    assert "no-store" in response.headers.get("Cache-Control", "")


def test_realadmin_overview_handles_stale_status_and_cron_mismatch(tmp_path, monkeypatch):
    runtime, status, admin = setup_env(tmp_path)
    snapshot = json.loads((status / "execution.json").read_text(encoding="utf-8"))
    snapshot["observed"] = time.time() - 60
    (status / "execution.json").write_text(json.dumps(snapshot), encoding="utf-8")
    (runtime / "crontab.txt").write_text("0 1 * * *\n", encoding="utf-8")
    client, _app = make_client(monkeypatch, runtime, status, admin)
    headers = login(client)
    data = client.get("/api/overview", headers=headers).json["data"]
    assert data["execution"] == {"availability": "stale"}
    assert data["cron"]["available"] is True and data["cron"]["expression"] == "0 1 * * *"
    assert data["cron"]["expected"] == "23 8 * * *" and data["cron"]["matches"] is False
    (runtime / "crontab.txt").write_text("23 8 * * *\n0 1 * * *\n", encoding="utf-8")
    data = client.get("/api/overview", headers=headers).json["data"]
    assert data["cron"] == {"available": False, "expression": None,
                            "expected": "23 8 * * *", "matches": None}


def test_realadmin_captcha_save_preserves_config_and_keeps_key(tmp_path, monkeypatch):
    runtime, status, admin = setup_env(tmp_path)
    config_path = runtime / "config.json"
    before = json.loads(config_path.read_text(encoding="utf-8"))
    client, _app = make_client(monkeypatch, runtime, status, admin)
    headers = login(client)

    unsigned = client.put("/api/captcha-settings", json={"vision_base": "x", "vision_model": "y"})
    assert unsigned.status_code == 403
    assert json.loads(config_path.read_text(encoding="utf-8")) == before

    for bad in (
        {"vision_base": "ftp://bad", "vision_model": "m"},
        {"vision_base": "https://v.invalid/v1", "vision_model": "m", "vision_timeout": 0},
        {"vision_base": "https://v.invalid/v1", "vision_model": "m", "vision_timeout": 601},
        {"vision_base": "https://v.invalid/v1", "vision_model": ""},
    ):
        res = client.put("/api/captcha-settings", json=bad, headers=headers)
        assert res.status_code == 400, bad
        assert json.loads(config_path.read_text(encoding="utf-8")) == before

    res = client.put("/api/captcha-settings", headers=headers, json={
        "vision_base": "https://vision2.invalid/v1/", "vision_model": "model-new", "vision_timeout": 90,
    })
    assert res.status_code == 200, res.get_data(as_text=True)
    assert res.json["ok"] is True and res.json["message"] == "验证码设置已保存"
    assert res.json["data"] == {
        "vision_base": "https://vision2.invalid/v1", "vision_model": "model-new",
        "vision_timeout": 90, "vision_key_set": True,
    }
    text = json.dumps(res.json, ensure_ascii=False)
    assert OLD_KEY not in text
    saved = json.loads(config_path.read_text(encoding="utf-8"))
    assert saved["captcha_service"] == {
        "vision_base": "https://vision2.invalid/v1", "vision_model": "model-new",
        "vision_timeout": 90, "vision_key": OLD_KEY,
    }
    assert saved["users"] == before["users"]
    assert saved["default_user_agent"] == "UA-SECRET" and saved["extra_top"] == "EXTRA-MARKER"

    res = client.put("/api/captcha-settings", headers=headers, json={
        "vision_base": "https://vision2.invalid/v1", "vision_model": "model-new",
        "vision_timeout": 120, "vision_key": NEW_KEY,
    })
    assert res.status_code == 200
    assert NEW_KEY not in json.dumps(res.json, ensure_ascii=False)
    assert json.loads(config_path.read_text(encoding="utf-8"))["captcha_service"]["vision_key"] == NEW_KEY

    res = client.put("/api/captcha-settings", headers=headers, json={
        "vision_base": "", "vision_model": "", "vision_timeout": 90, "clear_vision_key": True,
    })
    assert res.status_code == 200 and res.json["data"]["vision_key_set"] is False
    saved = json.loads(config_path.read_text(encoding="utf-8"))
    assert saved["captcha_service"] == {
        "vision_base": "", "vision_model": "", "vision_timeout": 90, "vision_key": "",
    }
    assert saved["users"] == before["users"] and saved["extra_top"] == "EXTRA-MARKER"

    assert client.put("/api/captcha-settings", data="not-json", headers=headers,
                      content_type="text/plain").status_code == 400
    assert client.put("/api/captcha-settings", json=["not", "object"], headers=headers).status_code == 400
    assert json.loads(config_path.read_text(encoding="utf-8")) == saved


def test_realadmin_missing_or_broken_config_does_not_write(tmp_path, monkeypatch):
    runtime, status, admin = setup_env(tmp_path, config=False)
    client, _app = make_client(monkeypatch, runtime, status, admin)
    headers = login(client)
    data = client.get("/api/overview", headers=headers).json["data"]
    assert data["config"]["exists"] is False and data["config"]["valid"] is False
    assert "不存在" in data["config"]["error"]
    assert data["execution"]["availability"] == "fresh"
    assert client.get("/api/captcha-settings", headers=headers).status_code == 503
    res = client.put("/api/captcha-settings", headers=headers,
                     json={"vision_base": "", "vision_model": "", "vision_timeout": 90})
    assert res.status_code == 503 and res.json["ok"] is False
    assert not (runtime / "config.json").exists()

    (runtime / "config.json").write_text("{broken", encoding="utf-8")
    data = client.get("/api/overview", headers=headers).json["data"]
    assert data["config"]["exists"] is True and data["config"]["valid"] is False
    assert "无法解析" in data["config"]["error"]
    assert client.get("/api/captcha-settings", headers=headers).status_code == 503
    assert client.put("/api/captcha-settings", headers=headers,
                      json={"vision_base": "https://v.invalid/v1", "vision_model": "m"}).status_code == 503
    assert (runtime / "config.json").read_text(encoding="utf-8") == "{broken"


def test_realadmin_network_scope_before_public_routes(tmp_path, monkeypatch):
    monkeypatch.setenv("QDJOB_REALADMIN_NETWORKS", "127.0.0.1/32, 192.0.2.0/24")
    runtime, status, admin = setup_env(tmp_path)
    client, _app = make_client(monkeypatch, runtime, status, admin)
    assert client.get("/api/health", environ_base={"REMOTE_ADDR": "192.0.2.55"}).status_code == 200
    assert client.get("/login", environ_base={"REMOTE_ADDR": "192.0.2.55"}).status_code == 200
    for path in ("/api/health", "/login", "/", "/api/overview", "/api/captcha-settings"):
        res = client.get(path, environ_base={"REMOTE_ADDR": "198.51.100.1"},
                         headers={"X-Forwarded-For": "192.0.2.55"})
        assert res.status_code == 403, path
    monkeypatch.setenv("QDJOB_REALADMIN_NETWORKS", "127.0.0.1/32,,bad")
    with pytest.raises(ValueError, match="网段"):
        create_app(workdir=str(tmp_path / "bad-net"), password=PASSWORD, mode="realadmin",
                   runtime_dir=str(runtime))


def test_realadmin_init_password_and_cli_parsing(tmp_path, monkeypatch, capsys):
    import webui

    monkeypatch.delenv("QDJOB_REALADMIN_PASSWORD", raising=False)
    monkeypatch.delenv("QDJOB_UI_PASSWORD", raising=False)
    monkeypatch.delenv("QDJOB_RUNTIME_DIR", raising=False)
    args = webui.parse_args(["--mode", "realadmin", "--runtime-dir", "/tmp/r"])
    assert args.mode == "realadmin" and args.port == 33992 and args.runtime_dir == "/tmp/r"
    with pytest.raises(SystemExit):
        webui.parse_args(["--mode", "realadmin"])
    init_args = webui.parse_args(["--mode", "realadmin", "--init-password", "--workdir", "/tmp/w"])
    assert init_args.init_password is True
    with pytest.raises(SystemExit):
        webui.parse_args(["--mode", "realadmin", "--runtime-dir", "/tmp/r", "--debug"])
    with pytest.raises(SystemExit):
        webui.parse_args(["--mode", "reports", "--runtime-dir", "/tmp/r"])

    runtime, status, _admin = setup_env(tmp_path)
    state = tmp_path / "admin-state"
    secret = "realadmin-init-password-123"
    monkeypatch.setattr("getpass.getpass", lambda prompt: secret)
    monkeypatch.setenv("QDJOB_STATUS_DIR", str(status))
    monkeypatch.setenv("QDJOB_EXPECTED_CRON", "23 8 * * *")
    assert webui.main(["--mode", "realadmin", "--init-password", "--workdir", str(state)]) == 0
    saved = state / ".webui_auth.json"
    assert saved.is_file() and secret.encode() not in saved.read_bytes()
    assert secret not in capsys.readouterr().out
    with pytest.raises(SystemExit, match="已存在"):
        webui.main(["--mode", "realadmin", "--init-password", "--workdir", str(state)])
    app = create_app(workdir=str(state), mode="realadmin", runtime_dir=str(runtime))
    app.testing = True
    client = app.test_client()
    response = client.post("/api/auth/login", json={"password": secret})
    assert response.status_code == 200
    assert client.get("/api/overview").json["ok"] is True
