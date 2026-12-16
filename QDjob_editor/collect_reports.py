"""独立日志采集进程。只需 Python 标准库，不启动网页或调度器。"""

import argparse
import sqlite3
import time
from pathlib import Path

from runtime.run_history import RunHistory


def main():
    parser = argparse.ArgumentParser(description="只读采集运行日志")
    parser.add_argument("--log-dir", required=True, type=Path)
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--once", action="store_true", help="只采集一次后退出")
    args = parser.parse_args()
    source, database = args.log_dir.resolve(), args.database.resolve()
    if not source.is_dir() or database.is_relative_to(source):
        parser.error("需要有效的日志目录及独立的摘要库路径")
    database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    history = RunHistory(database, source)
    while True:
        try:
            history.sync()
        except (OSError, sqlite3.Error) as exc:
            print("采集失败，错误类型为", type(exc).__name__, flush=True)
            if args.once:
                return 1
        if args.once:
            return 0
        time.sleep(30)


if __name__ == "__main__":
    raise SystemExit(main())
