"""调度接管前只读核对。仅在新建临时目录中演练，命令行没有生产切换操作。"""

import argparse
import json
import sqlite3
import sys
import tempfile
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from runtime.cron_rules import DISABLE_MARK, match_cron
from runtime.handover import REASONS, ScheduleHandover, inspect_source
from runtime.run_history import RunHistory
from runtime.run_manager import ExecutionGate
from runtime.run_reports import SIGNIN_RESULTS, previous_reason

MESSAGES = {
    **REASONS,
    "schedule_difference": "历史触发和当前计划存在差异，请核对过去的计划变更",
    "latest_unknown": "最近一批缺少确定结果，需要人工核对",
    "history_mismatch": "重放结果与已存摘要不一致",
    "collector_warning": "采集进程未及时更新或存在告警",
    "no_history": "缺少可核对的运行历史",
    "source_changed": "检查期间原计划或运行标记发生了变化",
}
SUMMARY_FIELDS = (
    "started_at",
    "finished_at",
    "exit_code",
    "started",
    "completed",
    "attention",
    "failed",
    "stopped",
)


def _read_copy(database, destination):
    with (
        closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as src,
        closing(sqlite3.connect(destination)) as dst,
    ):
        src.backup(dst)
        if dst.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("备份完整性检查失败")


def _all_reports(db):
    history = RunHistory.readonly(db)
    page = history.query(limit=100)
    records = page["items"]
    while len(records) < page["total"]:
        page = history.query(page=page["page"] + 1, limit=100)
        records.extend(page["items"])
    return {item["id"]: item for item in records}, page["warning"]


def _schedule_review(saved, expression):
    """按日志的本地时间逐分钟回放，最多核对最近 31 天，不推算日志区间外的任务。"""
    if not saved or not expression:
        return None
    events = [
        (datetime.fromisoformat(r["started_at"]).replace(second=0), r["trigger"]) for r in saved.values()
    ]
    end = max(stamp for stamp, _ in events)
    step = timedelta(minutes=1)
    first = max(min(stamp for stamp, _ in events), end - timedelta(days=31) + step)
    starts = Counter(stamp for stamp, _ in events if stamp >= first)
    scheduled = Counter(stamp for stamp, kind in events if stamp >= first and kind == "scheduled")
    due = set()
    current = first
    while current <= end:
        if match_cron(expression, current):
            due.add(current)
        if current == end:
            break
        current += step
    matched = len(due.intersection(scheduled))
    return {
        "from": first.isoformat(" ", timespec="minutes"),
        "through": end.isoformat(" ", timespec="minutes"),
        "expected": len(due),
        "matched": matched,
        "missing": len(due) - matched,
        "unexpected": sum(scheduled.values()) - matched,
        "manual_at_due": sum(kind == "manual" and stamp in due for stamp, kind in events),
        "same_minute": sum(n > 1 for n in starts.values()),
    }


def _signin_refinement_only(saved, replay):
    """只解释旧版泛化文案到新版明确终态的单向差异，不放宽完整比对。"""
    if not saved or saved == replay:
        return False
    tasks = [
        dict(task, reason="执行完成")
        if task["task"] == "签到任务" and task["status"] == "completed" and task["reason"] in SIGNIN_RESULTS.values()
        else task
        for task in replay["tasks"]
    ]
    return saved == dict(replay, tasks=tasks)


def _business_refinement_only(saved, replay):
    """兼容已细分签到和未细分签到的两代旧摘要，不把纯签到差异重复计数。"""
    if not saved or saved == replay:
        return False
    tasks = [dict(task, reason=previous_reason(task)) for task in replay["tasks"]]
    if tasks == replay["tasks"]:
        return False
    previous = dict(replay, tasks=tasks)
    return saved == previous or _signin_refinement_only(saved, previous)


def inspect_handover(legacy, database, expected):
    """从只读快照和仍保留的源日志分别生成摘要，逐批比对。"""
    legacy = Path(legacy).resolve()
    before = inspect_source(legacy, expected)
    with tempfile.TemporaryDirectory(prefix="qdjob-review-") as tmp:
        snapshot = Path(tmp) / "snapshot.db"
        replay = Path(tmp) / "replay.db"
        _read_copy(Path(database), snapshot)
        saved, warning = _all_reports(snapshot)
        RunHistory(replay, legacy / "logs").sync()
        rebuilt, replay_warning = _all_reports(replay)
    issues = list(before["issues"])
    if before != inspect_source(legacy, expected):
        issues.append("source_changed")
    if warning or replay_warning:
        issues.append("collector_warning")
    matched = sum(saved.get(key) == value for key, value in rebuilt.items())
    if matched != len(rebuilt) or matched != len(saved):
        issues.append("history_mismatch")
    if not saved:
        issues.append("no_history")
    elif next(iter(saved.values()))["process"] in ("running", "unknown"):
        issues.append("latest_unknown")
    schedule = _schedule_review(saved, before["expression"])
    if schedule and any(schedule[key] for key in ("missing", "unexpected", "manual_at_due", "same_minute")):
        issues.append("schedule_difference")
    latest = {}
    for item in saved.values():
        if item["trigger"] not in latest:
            latest[item["trigger"]] = {key: item[key] for key in SUMMARY_FIELDS}
    return {
        "expression": before["expression"],
        "schedule": schedule,
        "saved": len(saved),
        "replayed": len(rebuilt),
        "matched": matched,
        "signin_refined": sum(_signin_refinement_only(saved.get(k), v) for k, v in rebuilt.items()),
        "business_refined": sum(_business_refinement_only(saved.get(k), v) for k, v in rebuilt.items()),
        "missing_end": sum(not row["finished_at"] for row in saved.values()),
        "latest": latest,
        "issues": issues,
        "messages": [MESSAGES[key] for key in issues],
    }


def _require(ok, message):
    if not ok:
        raise RuntimeError(message)


def rehearse(*, release=False, sudo_docker=False):
    """使用临时计划和虚构配置，发行版演练只允许离线、空目录运行。"""
    from core.web_config import export_task_changes
    from runtime.simulator import simulation_command

    command = simulation_command()
    if release:
        command = [
            "docker",
            "run",
            "--rm",
            "--pull=never",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--tmpfs=/app:rw,nosuid,noexec,size=32m",
            "--tmpfs=/tmp:rw,nosuid,exec,size=256m",
            "--workdir=/app",
            "--entrypoint=/bin/sh",
            "janiquiz/qdjob:v1.4.5",
            "-ec",
            "exec /usr/local/bin/QDjob",
        ]
        if sudo_docker:
            command = ["sudo", "-n", *command]
    with tempfile.TemporaryDirectory(prefix="qdjob-handover-") as tmp:
        old, new = Path(tmp) / "legacy", Path(tmp) / "candidate"
        old.mkdir()
        plan = old / "crontab.txt"
        config = old / "config.json"
        plan.write_bytes(b"23 8 * * *\n")
        config.write_text(
            json.dumps({"users": [{"username": "测试", "tasks": {"签到任务": True}}]}),
            encoding="utf8",
        )
        backup = {path: path.read_bytes() for path in (plan, config)}
        disabled = old / DISABLE_MARK
        clock = datetime(2026, 12, 12, 8, 22).timestamp()
        gate = ExecutionGate(new, command, clock=lambda: clock)
        handover = ScheduleHandover(gate, old, "23 8 * * *")
        _require(
            handover.activate().get("reason") == "legacy_enabled",
            "原调度启用期间未能阻止接管",
        )
        disabled.write_text("disabled\n", encoding="utf8")
        _require(handover.activate()["ok"], "候选调度启用失败")
        _require(handover.tick().get("reason") == "transition_minute", "交接当分钟触发了任务")
        # 模拟调度进程错过一天的计划分钟。回退时钟后也不能补跑。
        clock += 120
        _require(handover.tick().get("reason") == "not_due", "错过计划分钟后进行了补跑")
        clock -= 60
        _require(handover.tick().get("reason") == "already_checked", "时钟回退后进行了补跑")
        clock = datetime(2026, 12, 13, 8, 22).timestamp()
        run_ids = {}
        for trigger in ("scheduled", "manual"):
            clock += 60
            if release:
                # 两种固定输入都不挂载宿主数据。定时用空用户配置，手动故意不提供配置。
                gate.command[-1] = (
                    "echo '{\"users\":[]}' > config.json && exec /usr/local/bin/QDjob"
                    if trigger == "scheduled"
                    else "exec /usr/local/bin/QDjob"
                )
            receipt = handover.tick() if trigger == "scheduled" else handover.submit("manual")
            _require(receipt["ok"], "未取得启动回执")
            state = gate.wait(receipt["id"], timeout=30)
            _require(
                state.get("exit_code") == 0,
                f"演练进程未正常退出，退出码 {state.get('exit_code')}",
            )
            run_ids[trigger] = receipt["id"]
            if trigger == "scheduled":
                _require(handover.tick().get("reason") == "already_checked", "同分钟调度重复提交")
            _require(
                handover.submit("manual").get("reason") == "duplicate",
                "同分钟重复执行未拦截",
            )
        _require(not handover.pause()["safe_to_resume"], "同分钟恢复未拦截")
        clock += 60
        _require(handover.pause()["safe_to_resume"], "存在未完成的批次")
        _require(gate.submit("manual").get("reason") == "paused", "暂停后仍允许提交")
        # 只对临时样本模拟配置变更和字节级恢复，原账户目录从未挂载。
        draft = new / "draft.json"
        export_task_changes(config, draft, "测试", {"签到任务": False})
        config.write_bytes(draft.read_bytes())
        plan.write_bytes(b"30 9 * * *\n")
        for path, contents in backup.items():
            path.write_bytes(contents)
        disabled.unlink()
        _require(
            all(path.read_bytes() == content for path, content in backup.items()),
            "备份恢复不一致",
        )
        _require(
            handover.activate().get("reason") == "legacy_enabled",
            "原调度恢复后仍允许接管",
        )
        history = RunHistory(new / "reports.sqlite3", new / "logs")
        reports = history.query()["items"]
        _require(len(reports) == 2, "演练批次数不一致")
        result = {
            "mode": "release" if release else "simulation",
            "batches": len(reports),
            "restored": True,
            "same_minute_blocked": True,
            "missed_minute_skipped": True,
        }
        for report in reports:
            trigger = report["trigger"]
            _require(
                report["id"] == run_ids[trigger] and report["exit_code"] == 0,
                "退出记录无法关联",
            )
            expected = (2, 1, 1, "partial")
            if release:
                missing = trigger == "manual"
                expected = (0, 0, 0, "failed" if missing else "unknown")
                _require(
                    report["issues"] == (["预检查失败"] if missing else []),
                    "预检查结果与演练预期不符",
                )
            _require(
                tuple(report[key] for key in ("started", "completed", "attention", "outcome")) == expected,
                "任务统计与演练预期不符",
            )
            result[trigger] = {key: report[key] for key in (*SUMMARY_FIELDS, "outcome", "issues")}
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="只读核对或隔离演练，均不会切换真实调度")
    commands = parser.add_subparsers(dest="command", required=True)
    review = commands.add_parser("inspect", help="只读核对原计划、历史库与日志副本")
    review.add_argument("--legacy-dir", type=Path, required=True)
    review.add_argument("--report-db", type=Path, required=True)
    review.add_argument("--expected-cron", required=True)
    drill = commands.add_parser("rehearse", help="在全新临时目录中演练交接和恢复")
    drill.add_argument("--release", action="store_true", help="离线使用本机已有的 v1.4.5 镜像")
    drill.add_argument("--sudo-docker", action="store_true", help="仅对演练容器使用 sudo -n docker")
    args = parser.parse_args(argv)
    try:
        if args.command == "inspect":
            result = inspect_handover(args.legacy_dir, args.report_db, args.expected_cron)
        else:
            if args.sudo_docker and not args.release:
                parser.error("--sudo-docker 仅适用于 --release")
            result = rehearse(release=args.release, sudo_docker=args.sudo_docker)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(
            "检查中止，请核对目录、权限及数据格式。错误类型为",
            type(exc).__name__,
            file=sys.stderr,
        )
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 2 if result.get("issues") else 0


if __name__ == "__main__":
    raise SystemExit(main())
