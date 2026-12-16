"""源码启动入口。导入本模块或查看帮助时不启动任何任务。"""

import argparse
import logging
import sys
from pathlib import Path


SOURCE = Path(__file__).resolve().parent


def main(argv=None):
    parser = argparse.ArgumentParser(allow_abbrev=False, description="QDjob 源码入口，离线演练请显式指定模拟配置")
    simulation = parser.add_mutually_exclusive_group()
    simulation.add_argument("--simulate", type=Path, metavar="FILE", help="使用虚构配置运行一次离线任务")
    simulation.add_argument("--simulate-stdin", action="store_true", help="从标准输入读取一批虚构配置")
    args = parser.parse_args(argv)
    if args.simulate is not None or args.simulate_stdin:
        from QDjob.simulation import simulate

        logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
        return simulate(args.simulate)

    # 保留完整源码树的原入口。离线镜像中没有业务客户端，缺参数时直接退出。
    if not (SOURCE / "QDjob.py").is_file():
        parser.error("离线镜像需要 --simulate FILE")
    # 旧模块仍按脚本目录导入同级文件。包根优先，兼容 -m 和隔离解释器。
    if str(SOURCE) not in sys.path:
        sys.path.insert(1, str(SOURCE))
    from QDjob.QDjob import MainApp

    MainApp().run()
    return 0


if __name__ == "__main__":
    # 直接执行脚本时先定位包根，避免将同名 QDjob.py 当作包。
    if not __package__:
        sys.path.insert(0, str(SOURCE.parent))
    raise SystemExit(main())
