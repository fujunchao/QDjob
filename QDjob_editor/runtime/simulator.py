"""供隔离演练使用的档案模拟入口和固定样例。"""

import json
import os
import stat
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def profile_gate(workdir, directory, clock=time.time):
    from runtime.execution import ExecutionGate

    command = [sys.executable, "-I", "-S", "-B", "-X", "utf8", ROOT / "QDjob/main.py", "--simulate-stdin"]
    return ExecutionGate(workdir, command, clock, simulation_dir=directory)


def simulation_input(directory, started):
    """只打开一次原子发布的快照，按监督进程准入时刻生成本批输入。"""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from QDjob.simulation import read_switches

    path = Path(directory) / "tasks.json"
    # 先拒绝链接和非普通文件，再用 Linux 打开标志消除检查与打开之间的竞争窗口。
    if path.is_symlink() or not path.is_file():
        raise ValueError
    # NONBLOCK 防止 FIFO 阻塞，NOFOLLOW 防止打开时被替换成符号链接。
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError
        users = read_switches(stream)
    data = {"simulation": True, "date": date.fromtimestamp(started).isoformat(), "users": users}
    return json.dumps(data, ensure_ascii=False).encode("utf8")


def simulation_command(*, paced=False):
    command = [sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve())]
    if paced:
        command.append("--paced")
    return command


if __name__ == "__main__":
    for index, event in enumerate(
        (
            "INFO - 离线演练，任务结果均为模拟数据",
            "INFO - 开始处理用户: 演练",
            "INFO - 开始执行任务: 签到任务",
            "INFO - 任务[签到任务]执行完成: 演练",
            "INFO - 开始执行任务: 每日抽奖任务",
            "WARNING - 任务[每日抽奖任务]因验证码中断: 演练",
        )
    ):
        # 常驻服务留出观察在途任务和验证停服的时间，离线核对工具直接完成。
        if index > 1 and "--paced" in sys.argv:
            time.sleep(2)
        print(time.strftime("%Y-%m-%d %H:%M:%S"), "-", event, flush=True)
