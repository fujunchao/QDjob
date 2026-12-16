"""只读模式仅注册本地登录、存活探测与摘要查询。"""

import os
import sqlite3
from pathlib import Path

from flask import jsonify, redirect, render_template, request, session, url_for
from runtime.execution_status import read_status
from runtime.run_history import ISSUES, RunHistory
from runtime.run_reports import OUTCOMES, PROCESSES, TRIGGERS


def register_reports(app, log_dir, get_csrf_token, report_db):
    status_dir = os.environ.get("QDJOB_STATUS_DIR")
    history = (
        RunHistory.readonly(report_db)
        if report_db
        else RunHistory(Path(app.config["WORKDIR"]) / "reports.sqlite3", log_dir)
    )

    @app.get("/api/health")
    def health():
        return jsonify(ok=True, data={"app": "qdjob-reports", "read_only": True, "scheduler": False})

    @app.get("/api/execution-status")
    def execution_status():
        return jsonify(ok=True, data=read_status(status_dir))

    @app.get("/login")
    def page_login():
        if session.get("auth"):
            return redirect(url_for("page_run"))
        return render_template("login.html")

    @app.get("/")
    def page_overview():
        return redirect(url_for("page_run"))

    @app.get("/run")
    def page_run():
        get_csrf_token()
        return render_template(
            "reports.html", outcomes=OUTCOMES, processes=PROCESSES, triggers=TRIGGERS, issues=ISSUES,
            show_execution=bool(status_dir),
        )

    @app.get("/api/runs")
    def runs():
        args = request.args
        try:
            data = history.query(
                day=args.get("day", ""),
                trigger=args.get("trigger", ""),
                outcome=args.get("outcome", ""),
                issue=args.get("issue", ""),
                page=int(args.get("page", 1)),
                limit=int(args.get("limit", 25)),
            )
        except ValueError:
            return jsonify(ok=False, message="请检查筛选条件、页码和每页数量。"), 400
        except sqlite3.Error:
            return jsonify(ok=False, message="暂时无法读取历史数据，请检查工作目录。"), 503
        return jsonify(ok=True, data=data)
