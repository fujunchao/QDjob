"""独立管理端的 HTTP 行为；手机短信由显式模拟服务代替。"""

import pytest

from webapp.web_editor import create_app


class FakePhoneService:
    @staticmethod
    def available():
        return True

    def __init__(self):
        self.sent = []
        self.verified = []
        self.closed = []

    def send_code(self, browser, profile, phone, version, flow_id="", captcha=None):
        self.sent.append((browser, profile, phone, version, flow_id, captcha))
        if not captcha:
            return {"status": "captcha_required", "flow_id": "demo-flow"}
        return {"status": "sent", "flow_id": "demo-flow"}

    def verify_code(self, browser, profile, phone, flow_id, code):
        self.verified.append((browser, profile, phone, flow_id, code))
        return {"status": "verified"}

    def drop_flow(self, browser, flow_id):
        self.closed.append((browser, flow_id))

    def drop_browser(self, browser):
        self.closed.append(browser)


def authenticated_client(app):
    client = app.test_client()
    assert client.get("/api/manage/state").status_code == 401
    result = client.post("/api/auth/login", json={"password": "独立管理口令-测试-123"})
    assert result.status_code == 200
    return client, {"X-CSRF-Token": result.json["data"]["csrf_token"]}


def test_manage_starts_without_editor_modules_and_never_starts_scheduler(tmp_path, monkeypatch):
    import importlib

    real_import = importlib.import_module

    def without_release_modules(name, *args, **kwargs):
        if name in {"core.device_manager", "webapp.web_service", "webapp.update_manager"}:
            raise ModuleNotFoundError(name=name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(importlib, "import_module", without_release_modules)
    monkeypatch.setattr(
        "runtime.scheduler.start_auto_scheduler",
        lambda: (_ for _ in ()).throw(AssertionError("管理模式不能启用调度")),
    )
    app = create_app(
        workdir=tmp_path / "manager",
        manage_password="独立管理口令-测试-123",
        mode="manage",
    )
    app.testing = True
    client = app.test_client()
    assert client.get("/api/health").json["data"] == {
        "app": "qdjob-manage", "read_only": False, "scheduler": False,
    }
    assert client.get("/").status_code == 302
    assert not (tmp_path / "manager/config.json").exists()
    assert not (tmp_path / "manager/cookies").exists()


def test_manager_password_and_workdir_are_independent(tmp_path, monkeypatch):
    monkeypatch.delenv("QDJOB_MANAGE_PASSWORD", raising=False)
    monkeypatch.setenv("QDJOB_WEBUI_PASSWORD", "报告口令-不可复用")
    with pytest.raises(ValueError, match="管理端.*独立口令"):
        create_app(workdir=tmp_path / "manager", mode="manage")
    app = create_app(
        workdir=tmp_path / "manager",
        manage_password="管理端独立口令-123",
        mode="manage",
    )
    client = app.test_client()
    assert client.post("/api/auth/login", json={"password": "报告口令-不可复用"}).status_code == 401
    assert client.post("/api/auth/login", json={"password": "管理端独立口令-123"}).status_code == 200


def test_profile_versions_tasks_and_phone_flow_are_auth_and_csrf_protected(tmp_path, monkeypatch):
    fake_phone = FakePhoneService()
    monkeypatch.setattr(
        "runtime.scheduler.start_auto_scheduler",
        lambda: pytest.fail("管理模式不能启用调度"),
    )
    app = create_app(
        workdir=tmp_path / "manager",
        manage_password="独立管理口令-测试-123",
        mode="manage",
        phone_login_service=fake_phone,
    )
    app.testing = True
    client, csrf = authenticated_client(app)

    assert client.get("/").status_code == 200
    assert "手机验证码登录" in client.get("/").get_data(as_text=True)
    assert client.get("/api/manage/state").json["data"]["scheduler"] is False
    assert client.post("/api/manage/profiles", json={"name": "演练账户"}).status_code == 403

    created = client.post("/api/manage/profiles", json={"name": "演练账户", "note": "虚构数据"}, headers=csrf)
    assert created.status_code == 201
    row = created.json["data"]
    assert row["profile"] == {"name": "演练账户", "note": "虚构数据", "version": None}
    assert row["tasks"] is not None

    state = client.get("/api/manage/state").json["data"]
    assert state["profiles"] == [row["profile"]]
    assert state["task_names"] == row["tasks"]
    assert state["scheduler"] is False
    assert not any(key in str(state).lower() for key in ("cookie", "password", "session_key"))

    changed = client.put(
        "/api/manage/profiles/%E6%BC%94%E7%BB%83%E8%B4%A6%E6%88%B7/tasks",
        json={"tasks": {"签到任务": False}}, headers=csrf,
    )
    assert changed.status_code == 200
    assert changed.json["data"]["tasks"]["签到任务"] is False
    assert changed.json["data"]["tasks"]["阅读时长上报"] is True
    assert client.get("/api/manage/state").json["data"]["tasks"]["演练账户"]["签到任务"] is False
    assert client.put(
        "/api/manage/profiles/%E6%BC%94%E7%BB%83%E8%B4%A6%E6%88%B7/tasks",
        json={"tasks": {"签到任务": 0}}, headers=csrf,
    ).status_code == 400
    assert client.put(
        "/api/manage/profiles/%E6%BC%94%E7%BB%83%E8%B4%A6%E6%88%B7/tasks",
        json={"tasks": {"未知任务": True}}, headers=csrf,
    ).status_code == 400

    assert client.post(
        "/api/manage/versions",
        json={"version": "7.9.999", "versioncode": "9001", "sdkversion": "450"}, headers=csrf,
    ).status_code == 201
    assert client.put(
        "/api/manage/profiles/%E6%BC%94%E7%BB%83%E8%B4%A6%E6%88%B7",
        json={"version": {"version": "7.9.999", "versioncode": "9001"}}, headers=csrf,
    ).status_code == 200
    assert client.delete(
        "/api/manage/versions?version=7.9.999&versioncode=9001", headers=csrf,
    ).status_code == 400

    export_response = client.get("/api/manage/export")
    assert export_response.status_code == 200
    assert "attachment" in export_response.headers["Content-Disposition"]
    export_data = export_response.json
    assert "profiles" in export_data and "versions" in export_data
    assert "login" not in export_response.get_data(as_text=True).lower()
    assert "session_key" not in export_response.get_data(as_text=True).lower()

    assert client.post(
        "/api/manage/phone/send-code",
        json={"profile": "演练账户", "phone": "not-a-phone"}, headers=csrf,
    ).status_code == 400
    assert client.put(
        "/api/manage/profiles/%E6%BC%94%E7%BB%83%E8%B4%A6%E6%88%B7",
        json={"version": {"version": "7.9.420", "versioncode": "1656"}}, headers=csrf,
    ).status_code == 200
    first = client.post(
        "/api/manage/phone/send-code",
        json={"profile": "演练账户", "phone": "13800138000"}, headers=csrf,
    )
    assert first.status_code == 200
    assert first.json["data"] == {"status": "captcha_required", "flow_id": "demo-flow"}
    assert "session_key" not in first.get_data(as_text=True).lower()
    sent = client.post(
        "/api/manage/phone/send-code",
        json={
            "profile": "演练账户", "phone": "13800138000", "flow_id": "demo-flow",
            "captcha": {"randstr": "human", "ticket": "human-ticket"},
        }, headers=csrf,
    )
    assert sent.json["data"]["status"] == "sent"
    verified = client.post(
        "/api/manage/phone/verify",
        json={"profile": "演练账户", "phone": "13800138000", "flow_id": "demo-flow", "code": "123456"},
        headers=csrf,
    )
    assert verified.json["data"] == {"status": "verified"}
    assert "演练账户" in (tmp_path / "manager/profiles.json").read_text(encoding="utf8")
    assert not (tmp_path / "manager/config.json").exists()
    assert not (tmp_path / "manager/cookies").exists()

    invalid = client.put(
        "/api/manage/profiles/%E6%BC%94%E7%BB%83%E8%B4%A6%E6%88%B7",
        json={"extra": "不应忽略"}, headers=csrf,
    )
    assert invalid.status_code == 400
    assert client.delete(
        "/api/manage/profiles/%E6%BC%94%E7%BB%83%E8%B4%A6%E6%88%B7", headers=csrf,
    ).status_code == 200
    assert fake_phone.sent[-1][2] == "13800138000"
    assert fake_phone.verified[-1][-1] == "123456"
    assert fake_phone.closed == []


def test_reports_and_editor_keep_separate_routes_and_manager_needs_its_own_password(tmp_path, monkeypatch):
    from webui import parse_args

    monkeypatch.delenv("QDJOB_WEBUI_PASSWORD", raising=False)
    monkeypatch.delenv("QDJOB_MANAGE_PASSWORD", raising=False)
    assert parse_args([]).mode == "reports" and parse_args([]).port == 33990
    assert parse_args(["--mode", "manage"]).port == 33991
    assert parse_args(["--mode", "editor"]).port == 33989

    with pytest.raises(SystemExit):
        parse_args(["--mode", "manage", "--log-dir", str(tmp_path)])
    with pytest.raises(ValueError, match="独立口令"):
        create_app(workdir=tmp_path / "no-password", mode="manage")

    reports = create_app(workdir=tmp_path / "reports", password="报告测试口令", mode="reports")
    report_client = reports.test_client()
    signed_in = report_client.post("/api/auth/login", json={"password": "报告测试口令"})
    assert signed_in.status_code == 200
    assert report_client.get("/api/manage/state").status_code == 404
    assert report_client.post(
        "/api/manage/profiles", json={"name": "x"},
        headers={"X-CSRF-Token": signed_in.json["data"]["csrf_token"]},
    ).status_code == 404
    assert "独立管理" not in report_client.get("/login").get_data(as_text=True)


def test_three_profile_limit_and_export_never_contains_login_flow(tmp_path):
    app = create_app(
        workdir=tmp_path / "manager", manage_password="独立管理口令-测试-123", mode="manage",
        phone_login_service=FakePhoneService(),
    )
    client, csrf = authenticated_client(app)
    for name in ("档案甲", "档案乙", "档案丙"):
        assert client.post("/api/manage/profiles", json={"name": name}, headers=csrf).status_code == 201
    fourth = client.post("/api/manage/profiles", json={"name": "档案丁"}, headers=csrf)
    assert fourth.status_code == 400 and "最多管理 3" in fourth.json["message"]
    assert client.get("/api/manage/state").json["data"]["max_users"] == 3
    backup = client.get("/api/manage/export")
    assert backup.status_code == 200
    assert "session" not in backup.get_data(as_text=True).lower()
    assert "cookie" not in backup.get_data(as_text=True).lower()


def test_manage_initial_password_and_report_process_do_not_share_files(tmp_path, monkeypatch):
    import webui

    for var in ('QDJOB_MANAGE_PASSWORD', 'QDJOB_LOG_DIR', 'QDJOB_REPORT_DB'):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv('QDJOB_WEBUI_PASSWORD', '报告口令不适用于管理端')
    state = tmp_path / 'management'
    monkeypatch.setattr('getpass.getpass', lambda _: '独立管理口令-测试-123')
    args = ['--mode', 'manage', '--init-password', '--workdir', str(state)]
    assert webui.main(args) == 0
    with pytest.raises(SystemExit, match='已存在'):
        webui.main(args)
    app = create_app(state, mode='manage')
    create_app(tmp_path / 'other', password='different')
    client, csrf = authenticated_client(app)
    assert client.get('/api/manage/state').status_code == 200
    assert client.post('/api/auth/logout', headers=csrf).status_code == 200
    assert client.get('/api/manage/state').status_code == 401
    assert not (state / '.webui_auth.json').exists()
    with pytest.raises(ValueError, match='独立'):
        create_app(state, mode='reports')
    with pytest.raises(ValueError, match='独立'):
        create_app(tmp_path / 'other', mode='manage', manage_password='test')


def test_invalid_create_and_duplicate_or_stale_update_leave_original_untouched(tmp_path):
    app = create_app(tmp_path, mode='manage', manage_password='独立管理口令-测试-123')
    client, headers = authenticated_client(app)
    base = '/api/manage/profiles'
    rejected = client.post(base, json={'name': 'x', 'tasks': {'签到任务': 0}}, headers=headers)
    assert rejected.status_code == 400 and not (tmp_path / 'profiles.json').exists()
    assert client.post(base, json={'name': 'x', 'note': '保留'}, headers=headers).status_code == 201
    original = (tmp_path / 'profiles.json').read_bytes()
    assert client.post(base, json={'name': ' x '}, headers=headers).status_code == 400
    assert client.put(base + '/y', json={'note': '测试'}, headers=headers).status_code == 400
    assert (tmp_path / 'profiles.json').read_bytes() == original
    assert client.post(base, data='{"name":"y","name":"z"}', content_type='application/json', headers=headers).status_code == 400
    for path in ('/api/run/manual', '/api/run/schedule', '/api/devices', '/api/config', '/api/update/start', '/api/login/password'):
        assert client.post(path, json={}, headers=headers).status_code == 404


def test_logout_clears_pending_phone_flow_once(tmp_path):
    phone = FakePhoneService()
    app = create_app(tmp_path, mode='manage', manage_password='独立管理口令-测试-123', phone_login_service=phone)
    assert sum(rule.rule == '/api/auth/logout' for rule in app.url_map.iter_rules()) == 1
    client, headers = authenticated_client(app)
    profile = {'name': '测试', 'version': {'version': '7.9.420', 'versioncode': '1656'}}
    client.post('/api/manage/profiles', json=profile, headers=headers)
    path = '/api/manage/phone/send-code'
    data = {'profile': '测试', 'phone': '13800138000'}
    assert client.post(path, json=data).status_code == 403 and not phone.sent
    assert client.post(path, json=data, headers=headers).status_code == 200
    assert client.post('/api/auth/logout', headers=headers).status_code == 200
    assert phone.closed == [phone.sent[0][0]]


def test_percent_encoded_names_are_not_decoded_twice(tmp_path):
    app = create_app(tmp_path, mode="manage", manage_password="独立管理口令-测试-123")
    client, headers = authenticated_client(app)
    base = "/api/manage/profiles"
    for name in ("%41", "A"):
        assert client.post(base, json={"name": name}, headers=headers).status_code == 201
    path = base + "/%2541"
    assert client.put(path, json={"note": "百分号"}, headers=headers).json["data"]["profile"]["name"] == "%41"
    assert client.put(path + "/tasks", json={"tasks": {"签到任务": False}}, headers=headers).status_code == 200
    state = client.get("/api/manage/state").json["data"]
    assert state["tasks"]["A"]["签到任务"] and not state["tasks"]["%41"]["签到任务"]
    assert client.delete(path, headers=headers).status_code == 200
    assert client.get("/api/manage/state").json["data"]["profiles"][0]["name"] == "A"


def test_manage_export_restores_only_to_unused_tables(tmp_path):
    def open_client(folder):
        return authenticated_client(create_app(tmp_path / folder, mode="manage", manage_password="独立管理口令-测试-123"))

    source, headers = open_client("source")
    version = {"version": "7.9.999", "versioncode": "9001"}
    for item in (dict(version, sdkversion="407"), dict(version="7.9.420", versioncode="1656", sdkversion="402")):
        assert source.post("/api/manage/versions", json=item, headers=headers).status_code == 201
    for name, link in (("样例甲", version), ("样例乙", None)):
        row = {"name": name, "note": "演练", "version": link, "tasks": {"签到任务": False}}
        assert source.post("/api/manage/profiles", json=row, headers=headers).status_code == 201
    backup = source.get("/api/manage/export").json
    dest, csrf = open_client("dest")
    path = "/api/manage/restore"
    assert dest.post(path, json=backup).status_code == 403
    assert dest.get("/api/manage/state").json["data"]["can_restore"]
    assert dest.post(path, json=backup, headers=csrf).status_code == 201
    assert not dest.get("/api/manage/state").json["data"]["can_restore"]
    assert dest.get("/api/manage/export").json == backup
    assert dest.post(path, json=dict(backup, profiles=[]), headers=csrf).status_code == 400
    assert dest.get("/api/manage/export").json == backup
    reopened, _ = open_client("dest")
    assert reopened.get("/api/manage/export").json == backup


def test_restore_rejects_unknown_fields_duplicates_and_partial_data(tmp_path):
    from core.web_config import default_tasks

    app = create_app(tmp_path, mode="manage", manage_password="独立管理口令-测试-123")
    client, headers = authenticated_client(app)
    profile = dict(name="A", version=None, note="", tasks=default_tasks())
    version = dict(version="7.9.999", versioncode="9001", sdkversion="401", source="local")
    valid = dict(schema=1, versions=[version], profiles=[profile])
    path = "/api/manage/restore"
    for payload in (
        dict(valid, schema=True), dict(valid, profiles=[profile, profile]), dict(valid, extra="x"),
        dict(valid, profiles=[dict(profile, token="x")]), dict(valid, versions=[version, version]),
        dict(valid, versions=[dict(version, extra=1)]), dict(valid, profiles=[dict(profile, tasks={})]),
        dict(valid, profiles=[dict(profile, tasks=dict(default_tasks(), 签到任务=0))]),
        dict(valid, profiles=[dict(profile, version=dict(version="未登记", versioncode="9001"))]),
        dict(valid, profiles=[dict(profile, name=str(i)) for i in range(4)]),
    ):
        assert client.post(path, json=payload, headers=headers).status_code == 400
    assert client.post(path, data='{"schema":1,"schema":1,"profiles":[],"versions":[]}',
                       content_type="application/json", headers=headers).status_code == 400
    assert not (tmp_path / "versions.json").exists() and not (tmp_path / "profiles.json").exists()


def test_restore_rolls_back_on_write_error_and_corruption_is_read_only(tmp_path, monkeypatch):
    from core import profiles
    from core.web_config import default_tasks

    app = create_app(tmp_path, mode="manage", manage_password="独立管理口令-测试-123")
    client, headers = authenticated_client(app)
    valid = dict(schema=1, versions=[dict(version="7.9.999", versioncode="9001", sdkversion="401", source="local")],
                 profiles=[dict(name="A", version=None, note="", tasks=default_tasks())])
    write = profiles.atomic_write_json

    def fail(path, data):
        if path.name == "profiles.json":
            raise OSError("private storage diagnostic")
        write(path, data)

    monkeypatch.setattr(profiles, "atomic_write_json", fail)
    response = client.post("/api/manage/restore", json=valid, headers=headers)
    assert response.status_code == 500 and "private" not in response.json["message"]
    assert not (tmp_path / "versions.json").exists() and not (tmp_path / "profiles.json").exists()
    (tmp_path / "profiles.json").write_bytes(b"private malformed")
    for path in ("/api/manage/state", "/api/manage/export"):
        result = client.get(path)
        assert result.status_code == 400 and "private" not in result.json["message"]
        assert "Content-Disposition" not in result.headers
    assert (tmp_path / "profiles.json").read_bytes() == b"private malformed"


def test_optional_component_failure_does_not_expose_internal_text(tmp_path, monkeypatch):
    phone = FakePhoneService()
    app = create_app(tmp_path, mode="manage", manage_password="独立管理口令-测试-123", phone_login_service=phone)
    client, headers = authenticated_client(app)
    profile = {"name": "样例", "version": {"version": "7.9.420", "versioncode": "1656"}}
    assert client.post("/api/manage/profiles", json=profile, headers=headers).status_code == 201

    def fail(*args):
        raise RuntimeError("private module diagnostic")

    monkeypatch.setattr(phone, "send_code", fail)
    result = client.post("/api/manage/phone/send-code", json={"profile": "样例", "phone": "13800138000"}, headers=headers)
    assert result.status_code == 503 and "private" not in result.json["message"]
    monkeypatch.setattr(phone, "available", fail)
    assert client.get("/api/manage/state").json["data"]["login_available"] is False
