"""在新建目录中监督一次源码演练，只返回经核对的脱敏摘要。"""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from runtime.execution import ExecutionGate
from runtime.run_history import RunHistory


ENTRY = Path(__file__).resolve().parents[1] / "QDjob" / "main.py"


def run_once(config, output, trigger):
    # 保留原路径最后一级，交由模拟入口拒绝符号链接。父进程不读取配置内容。
    command = [sys.executable, "-I", "-S", "-B", "-X", "utf8", ENTRY, "--simulate", config.absolute()]
    work = output / "work"
    history_dir = output / "history"
    history_dir.mkdir(mode=0o700)
    gate = ExecutionGate(work, command)
    receipt = gate.submit(trigger)
    if not receipt["ok"]:
        raise RuntimeError("未能确认模拟进程启动，请核对执行记录")
    result = gate.wait(receipt["id"], timeout=30)
    if result["state"] != "closed":
        raise RuntimeError("未能确认模拟进程结束，请核对执行记录")

    database = history_dir / "reports.sqlite3"
    RunHistory(database, work / "logs").sync(archive=True)
    page = RunHistory.readonly(database).query()
    if page["warning"] or page["total"] != 1 or page["previews"]:
        raise RuntimeError("模拟报告采集异常")
    report = page["items"][0]
    if (
        not report.get("simulation") or not report["finished_at"]
        or report["id"] != receipt["id"] or report["exit_code"] != result["exit_code"]
        or report["trigger"] != trigger
    ):
        raise RuntimeError("模拟报告与执行记录不一致")
    return {key: value for key, value in report.items() if key not in ("tasks", "blocked")}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--simulate", required=True, type=Path, help="虚构配置文件")
    parser.add_argument("--output", required=True, type=Path, help="要新建的输出目录")
    parser.add_argument("--trigger", choices=("manual", "scheduled"), default="manual",
                        help="仅标注来源，不启动定时器")
    args = parser.parse_args(argv)
    try:
        args.output.mkdir(mode=0o700)
    except OSError:
        print("无法新建演练目录，请在可写父目录下指定未使用的名称", file=sys.stderr)
        return 1
    try:
        summary = run_once(args.simulate, args.output, args.trigger)
    except (OSError, sqlite3.Error, RuntimeError) as exc:
        print(str(exc) if isinstance(exc, RuntimeError) else "读写演练记录失败", file=sys.stderr)
        return 1
    print(json.dumps(summary, ensure_ascii=False))
    return summary["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
