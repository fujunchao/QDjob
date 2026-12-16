"""在隔离容器内通过回环地址和执行服务控制通道验收。"""

import json
import os
import stat
import sys
import time
from datetime import date
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener


def browser(port):
    client = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
    headers = {"Content-Type": "application/json"}

    def api(path, method="GET", data=None, expected=200):
        raw = json.dumps(data).encode() if data is not None else None
        req = Request(f"http://127.0.0.1:{port}/api/{path}", raw, headers=headers, method=method)
        try:
            response = client.open(req, timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            assert response.status == expected, (path, response.status, expected)
            if expected < 400:
                assert "no-store" in response.headers["Cache-Control"]
                result = json.load(response)
                assert result["ok"], path
                return result["data"]

    api("manage/state" if port == 33991 else "runs", expected=401)
    password = Path("/check-password").read_text().strip()
    auth = api("auth/login", "POST", {"password": password})
    headers["X-CSRF-Token"] = auth["csrf_token"]
    api("run/manual", "POST", {}, 404)
    return api


def manage(create):
    api = browser(33991)
    state = api("manage/state")
    assert state["simulation_export"] and not state["scheduler"] and not state["login_available"]
    assert not Path("/status").exists() and not Path("/state/.qdjob-control.sqlite3").exists()
    if create:
        assert not state["profiles"]
        version = {"version": "7.9.420", "versioncode": "1656"}
        api("manage/versions", "POST", dict(version, sdkversion="455"), 201)
        for name, task in (("private-A", "签到任务"), ("private-B", "阅读时长上报")):
            api("manage/profiles", "POST", {"name": name, "version": version, "note": "private-note", "tasks": {task: False}}, 201)
    else:
        assert not state["tasks"]["private-A"]["签到任务"]
        api("manage/profiles/private-A/tasks", "PUT", {"tasks": {"签到任务": True}})
    users = json.loads(Path("/switches/tasks.json").read_bytes())["users"]
    assert len(users) == 2 and all(len(item["tasks"]) == 10 for item in users)
    assert users[0]["tasks"]["签到任务"] is not create and not users[1]["tasks"]["阅读时长上报"]
    print("管理端已发布两位虚构用户的开关" if create else "已通过管理页接口启用用户 1 的签到任务")


def check_restored(change):
    api = browser(33991)
    state = api("manage/state")
    version = {"version": "7.9.420", "versioncode": "1656"}
    assert dict(version, sdkversion="455", source="override") in state["versions"]
    assert state["profiles"] == [dict(name=name, version=version, note="private-note") for name in ("private-A", "private-B")]
    assert state["tasks"]["private-A"]["签到任务"] and not state["tasks"]["private-B"]["阅读时长上报"]
    if change:
        api("manage/profiles/private-A/tasks", "PUT", {"tasks": {"签到任务": False}})
    snapshot = Path("/switches/tasks.json").read_bytes()
    assert b"private" not in snapshot
    users = json.loads(snapshot)["users"]
    assert users[0]["tasks"]["签到任务"] is not change and not users[1]["tasks"]["阅读时长上报"]
    print("版本覆盖、两份档案和重建开关均匹配" + ("，已在升级副本修改开关" if change else ""))


def run_batch(trigger):
    from runtime.service_control import request

    def control(action):
        return request(Path("/state"), action)

    shared = Path("/switches")
    assert os.statvfs(shared).f_flag & os.ST_RDONLY
    assert [p.name for p in shared.iterdir()] == ["tasks.json"]
    snapshot = shared / "tasks.json"
    assert stat.S_IMODE(snapshot.stat().st_mode) == 0o600 and b"private" not in snapshot.read_bytes()
    assert set(json.loads(snapshot.read_bytes())) == {"simulation", "users"}
    assert not os.environ.get("QDJOB_MANAGE_PASSWORD")
    for path in ("/state/profiles.json", "/state/.manage_auth.json", "/check-password", "/history", "/input",
                 "/opt/QDjob/QDjob.py", "/opt/QDjob/enctrypt_qidian.py", "/opt/execution/core", "/opt/execution/webapp"):
        assert not Path(path).exists(), path
    status = control("status")
    assert status["mode"] == "simulation" and status["profile_simulation"] and not status["issues"]
    log = Path("/state/logs/manual_run.log")
    if trigger == "scheduled":
        assert status["state"] == "paused" and status["execution"]["state"] == "idle"
        assert control("manual")["reason"] == "paused" and control("activate")["ok"]
        deadline = time.monotonic() + 135
        while not log.exists() or "批次结束" not in log.read_text():
            assert time.monotonic() < deadline, "未等到定时模拟批次"
            time.sleep(0.5)
    else:
        assert status["state"] == "active"
        deadline = time.monotonic() + 75
        while time.localtime().tm_min % 2 == 0:
            assert time.monotonic() < deadline, "未等到手动窗口"
            time.sleep(0.5)
        receipt = control("manual")
        assert receipt["ok"] and receipt["mode"] == "simulation", receipt
    deadline = time.monotonic() + 10
    while (batch := control("status")["execution"])["running"]:
        assert time.monotonic() < deadline
    assert batch["state"] == "closed" and batch["exit_code"] == 0
    if trigger == "manual":
        assert receipt["id"] == batch["id"]
    assert control("manual")["reason"] == "duplicate"
    text = log.read_text()
    assert "private" not in text and text.count("批次结束") == (1 if trigger == "scheduled" else 2)
    assert text.count(batch["id"]) == 2
    # 只将批次号交给外层，随后用只读 HTTP 接口独立检查。
    print(batch["id"])


def reports(scheduled, manual):
    api = browser(33990)
    assert all(os.statvfs(path).f_flag & os.ST_RDONLY for path in ("/history", "/status"))
    assert all(not Path(path).exists() for path in ("/input", "/switches", "/state/.qdjob-control.sqlite3"))
    api("manage/state", expected=404)
    api("execution-status", "POST", {}, 405)
    deadline = time.monotonic() + 50
    while True:
        status, page = api("execution-status"), api("runs")
        if status.get("availability") == "fresh" and status["state"] == "paused" and page["total"] >= 2 and all(
            report["finished_at"] for report in page["items"]
        ):
            break
        assert time.monotonic() < deadline, "等待只读报告超时"
        time.sleep(1)
    assert status["mode"] == "simulation" and status["batch"] == "closed" and status["exit_code"] == 0
    assert not page["previews"] and not page["warning"] and page["total"] == 2 and "private" not in str(page)
    for trigger, run_id, skipped in (("scheduled", scheduled, 2), ("manual", manual, 1)):
        report, = api("runs?trigger=" + trigger)["items"]
        assert report["id"] == run_id and report["simulation"] and report["exit_code"] == 0
        assert report["trigger"] == trigger and report["users"] == 2 and report["outcome"] == "complete"
        assert report["simulation_date"] == report["started_at"][:10]
        count = 10 if date.fromisoformat(report["simulation_date"]).weekday() == 6 else 9
        assert report["skipped"] == skipped and report["started"] == report["completed"] == count * 2 - skipped
        assert [(r["user"], r["task"]) for r in report["tasks"] if r["status"] == "skipped"] == (
            ([(1, "签到任务")] if trigger == "scheduled" else []) + [(2, "阅读时长上报")]
        )
        print(trigger, "用户 2，完成", report["completed"], "跳过", skipped, "退出码 0，批次编号一致")
    assert page["totals"]["skipped"] == 3


if __name__ == "__main__":
    step = sys.argv[1]
    if step in ("create", "edit"):
        manage(step == "create")
    elif step in ("restored", "change"):
        check_restored(step == "change")
    elif step in ("manual", "scheduled"):
        run_batch(step)
    else:
        assert step == "reports"
        reports(*sys.argv[2:])
