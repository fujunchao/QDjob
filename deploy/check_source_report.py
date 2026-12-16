"""在无外部网络的报告容器中，以一次性口令核对只读网页与监督结果。"""

import json
import secrets
import sys

from webapp.web_editor import create_app


def check(name, receipt):
    expected = {
        "missing": (2, "manual", "failed", 0, 0, 0, 0, ["预检查失败"]),
        "empty": (0, "manual", "no_tasks", 0, 0, 0, 0, []),
        "sunday": (0, "scheduled", "complete", 2, 18, 18, 1, []),
    }
    password = secrets.token_urlsafe(32)
    app = create_app(workdir="/tmp/web", password=password, report_db="/history/reports.sqlite3")
    web = app.test_client()
    health = web.get("/api/health").json["data"]
    assert health["read_only"] is True and health["scheduler"] is False
    assert web.get("/api/runs").status_code == 401
    assert web.post("/api/auth/login", json={"password": password}).status_code == 200
    assert web.get("/run").status_code == 200
    assert web.get("/static/reports.js").status_code == 200
    page = web.get("/api/runs").json["data"]
    assert page["total"] == 1 and not page["warning"] and not page["previews"]
    report, = page["items"]
    assert report["simulation"] is True and report["finished_at"] and report["id"] == receipt["id"]
    fields = ("exit_code", "trigger", "outcome", "users", "started", "completed", "skipped", "issues")
    assert tuple(report[key] for key in fields) == expected[name]
    assert all(report[key] == value for key, value in receipt.items())
    assert report.get("simulation_date") == {"empty": "2026-12-14", "sunday": "2026-12-13"}.get(name)
    if name == "sunday":
        assert len(report["tasks"]) == 19
        assert any(t["user"] == 2 and t["reason"] == "今日已签到" for t in report["tasks"])
    print(name, "只读报告核对通过", json.dumps(receipt, ensure_ascii=False))


if __name__ == "__main__":
    check(sys.argv[1], json.loads(sys.argv[2]))
