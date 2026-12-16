"""
QDjob 配置编辑器 WebUI 启动入口。

用法（开发直跑 / 打包后均可）：
    python webui.py --log-dir /input --workdir /state

参数优先级：命令行 > 环境变量 > 默认值
环境变量：
    QDJOB_WORKDIR          工作目录（config.json / cookies / logs 所在目录）
    QDJOB_WEBUI_PASSWORD   报告端或旧版访问口令
    QDJOB_MANAGE_PASSWORD  独立管理口令
    QDJOB_HOST / QDJOB_PORT

特性：
    - 启动后自动打开默认浏览器（容器/无桌面环境自动跳过）
    - 打包版在桌面环境显示系统托盘图标（右键：打开界面 / 退出）
    - 只读报告端口 33990，独立管理端口 33991，原版编辑器端口 33989
"""

import argparse
import os
import sys
import threading

from core import web_config as wc

# 兼容非 UTF-8 控制台（如英文 Windows 的 cp1252）：保留原编码，仅避免编码异常
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace", line_buffering=True)
    except (AttributeError, OSError, ValueError):
        continue

DEFAULT_PORT = 33990


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="QDjob 配置编辑器 WebUI")
    parser.add_argument('--mode', choices=['reports', 'manage', 'editor', 'realadmin'], default='reports',
                        help='reports 为只读报告，manage 为独立基础管理，realadmin 为真实执行器管理端，editor 为发行版编辑器。')
    parser.add_argument('--report-db', default=os.environ.get('QDJOB_REPORT_DB'), help='只读摘要库')
    parser.add_argument('--log-dir', default=os.environ.get('QDJOB_LOG_DIR'), help='上游日志目录，只读')
    parser.add_argument('--runtime-dir', default=os.environ.get('QDJOB_RUNTIME_DIR', ''),
                        help='仅真实执行器管理端：真实执行器运行目录（含 config.json/crontab.txt）')
    parser.add_argument("--host", default=os.environ.get("QDJOB_HOST", "127.0.0.1"),
                        help="监听地址（容器内建议 0.0.0.0）")
    parser.add_argument("--port", type=int,
                        default=os.environ.get("QDJOB_PORT"),
                        help=f"监听端口（默认 {DEFAULT_PORT}）")
    parser.add_argument("--workdir", default="",
                        help="工作目录（config.json / cookies / logs 所在目录）")
    parser.add_argument("--password", default="",
                        help="报告或发行版编辑器的口令")
    parser.add_argument("--manage-password", default="",
                        help="仅限独立管理模式使用的独立口令")
    parser.add_argument("--init-password", action="store_true",
                        help="在报告端或管理端的独立目录中交互式设置首次登录口令，然后退出")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    parser.add_argument("--no-tray", action="store_true", help="不启用系统托盘图标")
    parser.add_argument("--debug", action="store_true", help="使用 Flask 调试服务器（开发用）")
    args = parser.parse_args(argv)
    if args.port is None:
        args.port = {"reports": DEFAULT_PORT, "manage": 33991, "editor": 33989, "realadmin": 33992}[args.mode]
    if (args.log_dir or args.report_db) and args.mode != 'reports':
        parser.error('日志只读接入仅适用于报告模式')
    if args.mode != 'manage' and args.manage_password:
        parser.error('--manage-password 仅适用于独立管理模式')
    if args.runtime_dir and args.mode != 'realadmin':
        parser.error('--runtime-dir 仅适用于真实执行器管理端')
    if args.mode == 'realadmin' and args.debug:
        parser.error('真实执行器管理端不支持调试模式')
    if args.mode == 'manage' and (args.password or args.debug):
        parser.error('独立管理端请使用 --init-password 或 --manage-password，且关闭调试模式')
    if args.mode == 'realadmin' and not args.init_password and not args.runtime_dir:
        parser.error('真实执行器管理端需要 --runtime-dir 或 QDJOB_RUNTIME_DIR')
    password_env = {'manage': 'QDJOB_MANAGE_PASSWORD', 'realadmin': 'QDJOB_REALADMIN_PASSWORD'}.get(
        args.mode, 'QDJOB_WEBUI_PASSWORD'
    )
    if args.init_password and (args.mode == 'editor' or args.password or args.manage_password or os.environ.get(password_env)):
        parser.error('首次设置仅适用于报告、独立管理或真实执行器管理模式，请勿同时指定该模式的其他口令')
    if not args.workdir:
        args.workdir = os.environ.get(
            {'manage': 'QDJOB_MANAGE_WORKDIR', 'realadmin': 'QDJOB_REALADMIN_WORKDIR'}.get(
                args.mode, 'QDJOB_WORKDIR'
            ), ''
        )
    return args


def _browse_host(host):
    return "127.0.0.1" if host in ("0.0.0.0", "", "::") else host


def main(argv=None):
    args = parse_args(argv)

    from runtime import lifecycle

    # 记录重启参数（在 chdir 之前，确保脚本路径有效）
    if lifecycle.is_compiled():
        lifecycle.set_restart_args([sys.executable] + sys.argv[1:])
    else:
        lifecycle.set_restart_args([sys.executable, os.path.abspath(sys.argv[0])] + sys.argv[1:])

    log_dir = os.path.abspath(args.log_dir) if args.log_dir else None
    default_dir = {
        "reports": os.path.expanduser("~/.qdjob-reports"),
        "manage": os.path.expanduser("~/.qdjob-manage"),
        "editor": os.getcwd(),
        "realadmin": os.path.expanduser("~/.qdjob-realadmin"),
    }[args.mode]
    workdir = os.path.abspath(args.workdir or default_dir)
    if args.mode == "editor":
        os.makedirs(workdir, exist_ok=True)
        os.chdir(workdir)
    if args.mode != "manage":
        wc.set_workdir(workdir)

    from webapp.web_editor import (
        create_app,
        prepare_manage_workdir,
        prepare_realadmin_workdir,
        prepare_report_workdir,
    )
    try:
        if args.init_password:
            from getpass import getpass

            from webapp import web_auth

            if args.mode == 'manage':
                path = prepare_manage_workdir(workdir)
                label = '管理'
            elif args.mode == 'realadmin':
                path = prepare_realadmin_workdir(workdir)
                label = '真实执行器管理'
            else:
                prepare_report_workdir(workdir, log_dir, args.report_db)
                path = web_auth.auth_path()
                label = '报告'
            if os.path.lexists(path):
                sys.exit('访问口令文件已存在，未覆盖。')
            password = getpass(f'新{label}口令（至少 12 位） ')
            if len(password) < 12:
                sys.exit('请使用至少 12 位的独立口令。')
            if password != getpass(f'再次输入{label}口令 '):
                sys.exit('两次口令不一致，未保存。')
            web_auth.set_password(password, create_only=True, path=path)
            print(f'{label}口令已初始化。')
            return 0
        app = create_app(workdir=workdir, password=args.password,
                         log_dir=log_dir, report_db=args.report_db,
                         mode=args.mode, manage_password=args.manage_password,
                         runtime_dir=args.runtime_dir if args.mode == 'realadmin' else None)
    except FileExistsError:
        sys.exit('文件或目录已存在，请检查工作目录。')
    except (ValueError, RuntimeError) as exc:
        sys.exit(str(exc))

    import app_info
    auth_source = app.config.get("AUTH_SOURCE", "none")
    url = f"http://{_browse_host(args.host)}:{args.port}"

    print("=" * 60)
    banner = {
        "reports": " QDjob 运行报告 · 只读",
        "manage": f" QDjob 独立管理端 · 调度关闭  {app_info.VERSION}",
        "editor": f" QDjob 配置编辑器 WebUI  {app_info.VERSION}",
        "realadmin": f" QDjob 真实执行器管理端 · 调度关闭  {app_info.VERSION}",
    }[args.mode]
    print(banner)
    print(f" 作者: {app_info.AUTHOR}    项目: {app_info.PROJECT}")
    print(f" 工作目录: {workdir}")
    print(f" 访问地址: {url}")
    print(f" 访问口令: {'已启用' if auth_source != 'none' else '未设置'}")
    if args.mode == "editor":
        from runtime import run_manager

        print(f" QDjob: {run_manager.describe_qdjob_command() or '未找到（手动执行功能不可用）'}")
    print("=" * 60)

    desktop = lifecycle.is_desktop_capable()
    if desktop and not args.no_browser:
        lifecycle.open_browser(url)

    def _serve():
        if args.debug:
            app.run(host=args.host, port=args.port, debug=True, use_reloader=False)
            return
        try:
            from waitress import serve
        except ImportError:
            print("[警告] 未安装 waitress，回退到 Flask 内置服务器")
            app.run(host=args.host, port=args.port, use_reloader=False)
            return
        serve(app, host=args.host, port=args.port, threads=8)

    # 托盘仅在“打包 + 桌面环境”下启用；否则前台阻塞运行
    use_tray = args.mode == "editor" and (not args.no_tray) and lifecycle.is_compiled() and desktop
    if use_tray:
        from runtime import tray
        server_thread = threading.Thread(target=_serve, name="qdjob-webui", daemon=True)
        server_thread.start()
        if not tray.run_tray(f"{app_info.PROJECT} 配置编辑器", url):
            server_thread.join()
    else:
        _serve()


if __name__ == "__main__":
    # 冻结打包时由同一程序承载监督进程，禁用网页、调度和托盘初始化。
    if sys.argv[1:] == ["--execution-worker"] and (getattr(sys, "frozen", False) or "__compiled__" in globals()):
        from runtime.execution import worker_main

        sys.exit(worker_main())
    sys.exit(main())
