"""独立管理端的外部行为。"""

import pytest
from test_run_history import MANUAL, PROOF, SCHEDULED
from webapp.web_editor import create_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("只读模式尝试启动调度或执行任务")

    monkeypatch.setattr("runtime.scheduler.start_auto_scheduler", forbidden)
    monkeypatch.setattr("runtime.run_manager.run_qdjob", forbidden)
    monkeypatch.setattr("runtime.run_manager.run_qdjob_blocking", forbidden)
    logs = tmp_path / "upstream"
    logs.mkdir()
    (logs / "manual_run.log").write_text(SCHEDULED + MANUAL, encoding="utf8")
    (logs / "webui.log").write_text(PROOF, encoding="utf8")
    app = create_app(workdir=tmp_path / "observer", password="test-only", log_dir=logs)
    app.testing = True
    return app.test_client()


def login(client):
    response = client.post("/api/auth/login", json={"password": "test-only"})
    assert response.status_code == 200
    return {"X-CSRF-Token": response.json["data"]["csrf_token"]}


def test_read_only_history(client, tmp_path):
    assert client.get("/api/execution-status").status_code == 401
    assert client.get("/api/health").json["data"]["scheduler"] is False
    assert client.get("/api/runs").status_code == 401
    assert client.get("/run").status_code == 302
    assert client.post("/api/auth/login", json={"password": "no"}).status_code == 401
    headers = login(client)
    assert client.get("/api/execution-status").json["data"] == {"availability": "disabled"}
    assert client.get("/run").status_code == 200
    assert 'id="execution"' not in client.get("/run").text
    page = client.get("/api/runs?trigger=scheduled").json["data"]
    assert page["total"] == 1 and page["items"][0]["process"] == "normal"
    assert client.get("/api/runs?day=oops").status_code == 400
    assert client.get("/api/runs?limit=5000000").status_code == 400
    assert client.get("/api/logs").status_code in (403, 404)
    for method, path in [
        ("POST", "/api/run/manual"),
        ("PUT", "/api/run/schedule"),
        ("DELETE", "/api/run/schedule"),
        ("POST", "/api/update/start"),
        ("PUT", "/api/config"),
        ("PUT", "/api/versions"),
        ("DELETE", "/api/versions"),
        ("POST", "/api/devices"),
        ("POST", "/api/profiles"),
        ("POST", "/api/instance/restart"),
    ]:
        result = client.open(path, method=method, json={}, headers=headers)
        assert result.status_code in (403, 404, 405), path
    assert client.get("/api/health").json["data"]["scheduler"] is False
    assert not (tmp_path / "observer/crontab.txt").exists()
    assert not (tmp_path / "observer/config.json").exists()
    assert client.post("/api/auth/logout").status_code == 403
    assert client.post("/api/auth/logout", headers=headers).status_code == 200
    assert client.get("/api/runs").status_code == 401


def test_status_expires_and_never_relays_private_fields(tmp_path, monkeypatch):
    import json
    import time

    public = tmp_path / "public"
    public.mkdir()
    monkeypatch.setenv("QDJOB_STATUS_DIR", str(public))
    web = create_app(workdir=tmp_path / "web", password="test-only").test_client()
    login(web)
    path = public / "execution.json"
    snapshot = dict(observed=time.time(), state="paused", mode="simulation", batch="closed", exit_code=7)

    def read(**changes):
        path.write_text(json.dumps(snapshot | changes), encoding="utf8")
        return web.get("/api/execution-status").json["data"]

    assert read(id="private", issues=["legacy_enabled"]) == {
        "availability": "fresh", "mode": "simulation", "state": "paused", "batch": "closed", "exit_code": 7
    }
    assert read(observed=time.time() - 31) == {"availability": "stale"}
    for bad in [dict(observed=time.time() + 60), dict(mode="private"), dict(exit_code=False),
                dict(state="active", batch="unknown"), dict(batch="running"), dict(batch=[]), dict(observed=1e100)]:
        assert read(**bad) == {"availability": "unavailable"}
    assert read(batch="unknown", exit_code=None)["batch"] == "unknown"
    path.write_bytes(b"{")
    assert web.get("/api/execution-status").json["data"] == {"availability": "unavailable"}
    assert web.get("/api/runs").status_code == 200


def test_empty_and_disabled_capabilities(tmp_path, monkeypatch):
    monkeypatch.delenv("QDJOB_WEBUI_PASSWORD", raising=False)
    with pytest.raises(ValueError, match="口令"):
        create_app(workdir=tmp_path / "new")
    with pytest.raises(ValueError, match="独立"):
        create_app(workdir=tmp_path / "app", log_dir=tmp_path / "app/logs", password="test-only")
    c = create_app(workdir=tmp_path / "new", password="test-only").test_client()
    login(c)
    assert c.get("/api/runs").json["data"]["total"] == 0
    assert c.get("/update").status_code == 404
    for resource in ["reports.css", "reports.js"]:
        assert c.get("/static/" + resource).status_code == 200


def test_split_reader_and_web_database(tmp_path):
    from runtime.run_history import RunHistory

    logs = tmp_path / "input"
    logs.mkdir()
    (logs / "manual_run.log").write_text(SCHEDULED, encoding="utf8")
    (logs / "webui.log").write_text(PROOF, encoding="utf8")
    db = tmp_path / "snapshot.sqlite3"
    reader = RunHistory(db, logs)
    reader.sync()
    snapshot = RunHistory.readonly(db)
    assert snapshot.query()["items"][0]["completed"] == 1
    (logs / "manual_run.log").write_text(SCHEDULED + MANUAL, encoding="utf8")
    assert snapshot.query()["total"] == 1
    reader.sync()
    assert snapshot.query()["total"] == 2
    c = create_app(workdir=tmp_path / "web", password="test-only", report_db=db).test_client()
    login(c)
    assert c.get("/api/runs").json["data"]["total"] == 2
    assert not (tmp_path / "web/reports.sqlite3").exists()


def test_issue_filters_keep_unknown_processes(client):
    login(client)
    data = client.get("/api/runs?issue=attention&limit=1").json["data"]
    assert data["total"] == 1
    assert data["items"][0]["outcome"] == "unknown"
    assert data["totals"]["attention"] == 1
    assert client.get("/api/runs?issue=stopped").json["data"]["total"] == 0
    assert client.get("/api/runs?issue=untrusted").status_code == 400
    all_runs = client.get("/api/runs?limit=1").json["data"]
    assert (all_runs["totals"]["started"], all_runs["totals"]["completed"]) == (2, 1)


def test_initialize_private_password_once_without_starting_server(tmp_path, monkeypatch, capsys):
    import webui

    monkeypatch.delenv("QDJOB_WEBUI_PASSWORD", raising=False)
    monkeypatch.delenv("QDJOB_LOG_DIR", raising=False)
    monkeypatch.delenv("QDJOB_REPORT_DB", raising=False)
    monkeypatch.setattr("getpass.getpass", lambda prompt: "只用于测试的临时口令1234")
    state = tmp_path / "state"
    args = ["--init-password", "--workdir", str(state)]
    assert webui.main(args) == 0
    saved = state / ".webui_auth.json"
    before = saved.read_bytes()
    assert "只用于测试".encode() not in before
    assert not (state / "reports.sqlite3").exists()
    assert "只用于测试" not in capsys.readouterr().out
    with pytest.raises(SystemExit, match="已存在"):
        webui.main(args)
    assert saved.read_bytes() == before
    c = create_app(workdir=state).test_client()
    assert c.post("/api/auth/login", json={"password": "只用于测试的临时口令1234"}).status_code == 200
    source = tmp_path / "source"
    source.mkdir()
    (source / "config.json").write_text("{}", encoding="utf8")
    with pytest.raises(SystemExit, match="独立"):
        webui.main(["--init-password", "--workdir", str(source)])
    assert not (source / ".webui_auth.json").exists()


def test_editor_requires_release_modules_before_scheduling(tmp_path, monkeypatch):
    import importlib

    from webui import parse_args

    for name in ("QDJOB_PORT", "QDJOB_LOG_DIR", "QDJOB_REPORT_DB"):
        monkeypatch.delenv(name, raising=False)
    assert parse_args([]).mode == "reports" and parse_args([]).port == 33990
    assert parse_args(["--mode", "editor"]).port == 33989
    real_import = importlib.import_module

    def without_private_modules(name, *args, **kwargs):
        if name == "core.device_manager":
            raise ModuleNotFoundError(name=name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(importlib, "import_module", without_private_modules)
    monkeypatch.setattr("runtime.scheduler.start_auto_scheduler", lambda: pytest.fail("意外启动调度"))
    with pytest.raises(RuntimeError, match="缺少发行版模块"):
        create_app(workdir=tmp_path / "editor", password="test-only", read_only=False)
    assert create_app(workdir=tmp_path / "reports", password="test-only").config["READ_ONLY"]


def test_invalid_or_unavailable_report_source(tmp_path):
    missing = tmp_path / "no-such-database"
    with pytest.raises(ValueError, match="只能选择一种"):
        create_app(workdir=tmp_path / "state", log_dir=tmp_path / "logs", report_db=missing)
    app = create_app(workdir=tmp_path / "state", password="test-only", report_db=missing)
    web = app.test_client()
    login(web)
    assert web.get("/api/runs").status_code == 503
    assert not missing.exists()


def test_report_network_scope_is_checked_before_public_routes(tmp_path, monkeypatch):
    monkeypatch.setenv("QDJOB_REPORT_NETWORKS", "127.0.0.1/32, 192.0.2.0/24")
    client = create_app(workdir=tmp_path / "web", password="test-only").test_client()
    assert client.get("/api/health").status_code == 200
    assert client.get("/login", environ_base={"REMOTE_ADDR": "192.0.2.55"}).status_code == 200
    for path in ("/api/health", "/login", "/api/runs", "/api/execution-status"):
        res = client.get(path, environ_base={"REMOTE_ADDR": "198.51.100.1"},
                         headers={"X-Forwarded-For": "192.0.2.55"})
        assert res.status_code == 403
    monkeypatch.setenv("QDJOB_REPORT_NETWORKS", "127.0.0.1/32,,bad")
    with pytest.raises(ValueError, match="网段"):
        create_app(workdir=tmp_path / "bad", password="test-only")


def test_distinct_signin_results_survive_collection_and_readonly_api(tmp_path):
    from runtime.run_history import RunHistory

    detail = SCHEDULED.replace("执行完成: 仅用于脱敏测试", "执行完成: 今日已签到")
    second = detail.split("\n", 1)[1].replace("今日已签到", "签到成功")
    (tmp_path / "manual_run.log").write_text(detail + second, encoding="utf8")
    (tmp_path / "webui.log").write_text(PROOF, encoding="utf8")
    db = tmp_path / "snapshot.sqlite3"
    RunHistory(db, tmp_path).sync()
    c = create_app(workdir=tmp_path / "web", password="test-only", report_db=db).test_client()
    login(c)
    data = c.get("/api/runs").json["data"]
    assert data["previews"] == [] and data["totals"]["completed"] == 2
    assert [t["reason"] for t in data["items"][0]["tasks"]] == ["今日已签到", "本次签到成功"]
    assert "仅用于脱敏测试" not in str(data)


def test_reward_history_rescan_and_readonly_api(tmp_path):
    from runtime.run_history import RunHistory

    data = SCHEDULED.split("开始执行任务:")[0] + "开始执行任务: 游戏中心任务\n"
    line = "2026-12-13 08:23:22 - Qidian - INFO - {}\n"
    data += "".join(line.format(msg) for msg in (
        "开始第1次尝试", "游戏中心任务已完成，奖励未领取", "开始领取游戏中心任务奖励",
    ))
    log = tmp_path / "manual_run.log"
    log.write_text(data, encoding="utf8")
    (tmp_path / "webui.log").write_text(PROOF, encoding="utf8")
    db = tmp_path / "snapshot.sqlite3"
    h = RunHistory(db, tmp_path)
    pending = h.query()["items"][0]
    assert pending["outcome"] == "unknown" and pending["tasks"][0]["reason"] == "曾待领取，缺少结果"
    data += "".join(line.format(msg) for msg in (
        "游戏任务领取成功", "任务[游戏中心任务]执行完成: 任务已完成",
        "开始执行任务: 广告加点任务", "任务[广告加点任务]执行完成: 已完成可执行子任务，剩余2个需阅读解锁",
        "开始执行任务: 章节卡任务", "开始第3次尝试", "未找到额外章节卡任务",
        "任务[章节卡任务]执行失败，已达到最大重试次数",
    ))
    log.write_text(data, encoding="utf8")
    h.sync()
    log.rename(tmp_path / "manual_run.log.1")
    log.write_text(data.split("游戏任务领取成功")[0], encoding="utf8")
    RunHistory(db, tmp_path).sync()
    c = create_app(workdir=tmp_path / "web", password="test-only", report_db=db).test_client()
    login(c)
    result = c.get("/api/runs").json["data"]
    assert result["total"] == 1 and result["totals"]["started"] == 3
    report = result["items"][0]
    assert report["id"] == pending["id"] and report["outcome"] == "partial"
    assert [t["reason"] for t in report["tasks"]] == ["游戏奖励已领取", "剩余2个子任务需阅读解锁", "未找到章节卡任务"]
    preview, = result["previews"]
    assert "未找到章节卡任务" in preview["text"] and "领取" not in preview["text"]
    for message in ("仅用于脱敏测试", "开始领取游戏中心任务奖励", "未找到额外章节卡任务"):
        assert message not in str(result) and message.encode() not in db.read_bytes()
