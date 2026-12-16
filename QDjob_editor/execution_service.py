"""候选执行服务。启动后保持暂停，只通过本机工作目录中的控制通道受理操作。"""

import argparse
import json
import os
import signal
import sqlite3
import sys
import threading
import time
from pathlib import Path

from runtime.execution import INVALID_SIMULATION, UNCERTAIN, ExecutionGate
from runtime.execution_status import FILENAME, publish_status
from runtime.handover import ScheduleHandover, inspect_source
from runtime.service_control import (
    ACTIONS,
    controller,
    dispatch,
    health,
    heartbeat,
    request,
)


class ExecutionService:
    """持有当前轮交接，顺序处理控制操作和定时检查。"""

    def __init__(self, handover, mode, runner=None):
        self.handover = handover
        self.mode = mode
        self.runner = dict(runner) if runner is not None else None
        self.stopping = False
        self.last_event = "paused"
        handover.pause()

    def _execution(self):
        execution = self.handover.gate.status()
        if execution["state"] == "unknown" and self.handover.revision:
            self._record(UNCERTAIN.copy())
        return execution

    def _invalid_switches(self):
        gate = self.handover.gate
        if gate.simulation_dir is None:
            return False
        from runtime.simulator import simulation_input

        try:
            simulation_input(gate.simulation_dir, gate.clock())
        except (ValueError, OSError, RecursionError):
            return True
        return False

    @property
    def state(self):
        if self.stopping:
            return "draining"
        return "active" if self.handover.revision else "paused"

    def status(self):
        control = self.handover
        issues = inspect_source(control.source, control.expression)["issues"]
        execution = self._execution()
        if execution["state"] == "unknown":
            issues.append("unknown")
        if self._invalid_switches():
            issues.append(INVALID_SIMULATION["reason"])
        if issues and control.revision:
            self._record({"ok": False, "reason": issues[0]})
        result = {
            "ok": True,
            "mode": self.mode,
            "profile_simulation": control.gate.simulation_dir is not None,
            "state": self.state,
            "plan": control.expression,
            "issues": issues,
            "execution": execution,
            "last_event": self.last_event,
        }
        if self.runner is not None:
            result["runner"] = self.runner
        return result

    def handle(self, action):
        if action == "status":
            return self.status()
        if action in ("pause", "stop"):
            result = self.handover.pause()
            self.stopping |= action == "stop"
            self.last_event = action
            return {"ok": True, **result}
        if self.stopping:
            return {"ok": False, "reason": "draining"}
        if action == "manual" and not self.handover.revision:
            return {"ok": False, "reason": "paused"}
        if self._execution()["state"] == "unknown":
            return UNCERTAIN.copy()
        if action == "activate":
            if self._invalid_switches():
                return self._record(INVALID_SIMULATION.copy())
            result = self.handover.activate()
            if result["ok"]:
                self.last_event = "activated"
            return result
        if action == "manual":
            result = self._record(self.handover.submit("manual"))
            if result["ok"]:
                message = "已启动模拟任务" if self.mode == "simulation" else "已启动执行器"
                return {"ok": True, "id": result["id"], "mode": self.mode, "message": message}
            return result
        raise ValueError("无效的服务操作")

    def _record(self, result):
        if result["ok"]:
            self.last_event = "started"
        else:
            reason = result["reason"]
            if reason not in ("transition_minute", "not_due", "already_checked"):
                self.last_event = reason
                if reason not in ("busy", "duplicate", "expired"):
                    self.handover.pause()
        return result

    def poll(self):
        if self.handover.revision and not self.stopping:
            if self._execution()["state"] == "unknown":
                return UNCERTAIN.copy()
            return self._record(self.handover.tick())
        return None

    def run(self, channel, stop, status_dir=None):
        due = 0
        publish_failed = False
        try:
            while True:
                if stop.is_set() and not self.stopping:
                    self.handle("stop")
                dispatch(channel, self.handle)
                if time.monotonic() >= due:
                    heartbeat(self.handover.gate.workdir)
                    if not stop.is_set():
                        self.poll()
                    if status_dir:
                        try:
                            publish_status(
                                status_dir, self.mode, self.state, self.handover.gate.status(),
                                runner=self.runner,
                            )
                            publish_failed = False
                        except OSError:
                            if not publish_failed:
                                print("无法写入状态快照，稍后重试。", file=sys.stderr)
                            publish_failed = True
                    due = time.monotonic() + 2
                if self.stopping:
                    current = self.handover.gate.status()
                    if not current["running"]:
                        return 2 if current["state"] == "unknown" else 0
                    time.sleep(0.2)
                else:
                    stop.wait(0.2)
        finally:
            self.handover.pause()
            if status_dir:
                try:
                    (status_dir / FILENAME).unlink(missing_ok=True)
                except OSError:
                    print("未能撤回状态快照，请等待快照过期。", file=sys.stderr)


def serve(args):
    work = args.workdir.resolve()
    old = args.legacy_dir.resolve()
    if not old.is_dir() or old.is_relative_to(work) or work.is_relative_to(old):
        raise ValueError("需要有效的原计划目录和独立的候选目录")
    status_path = os.environ.get("QDJOB_STATUS_DIR")
    status_dir = Path(status_path).resolve() if status_path else None
    if status_dir and any(status_dir.is_relative_to(p) or p.is_relative_to(status_dir) for p in (work, old)):
        raise ValueError("状态快照目录必须独立于执行目录和计划目录")
    shared = args.simulate_profiles
    if shared:
        if not shared.is_absolute() or shared.is_symlink() or not shared.is_dir():
            raise ValueError("模拟开关需要独立的只读目录")
        shared = shared.resolve()
        if any(shared.is_relative_to(p) or p.is_relative_to(shared) for p in (work, old, status_dir) if p):
            raise ValueError("模拟开关需要独立的只读目录")
    if args.executable:
        exe = args.executable
        if not exe.is_absolute() or not exe.is_file() or not os.access(exe, os.X_OK):
            raise ValueError("需要可执行文件的绝对路径")
    spec = None
    if args.runner_manifest:
        from runtime.runner import child_environment, load_runner, validate_layout

        spec = load_runner(args.runner_manifest)
        validate_layout(spec, work, status_dir)
    work.mkdir(mode=0o700, parents=True, exist_ok=True)
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    with controller(work) as channel:
        runner_public = None
        if spec is not None:
            runner_public = spec.public()
            gate = ExecutionGate(
                work,
                spec.argv,
                runtime_dir=spec.cwd,
                environment=child_environment(spec),
                log=spec.log,
                runner=runner_public,
            )
            mode = "executable"
        elif args.executable:
            gate = ExecutionGate(work, [args.executable.resolve()])
            mode = "executable"
        else:
            from runtime.simulator import profile_gate, simulation_command

            gate = profile_gate(work, shared) if shared else ExecutionGate(work, simulation_command(paced=True))
            mode = "simulation"
        handover = ScheduleHandover(gate, old, args.expected_cron)
        return ExecutionService(handover, mode, runner=runner_public).run(channel, stop, status_dir)


def main(argv=None):
    parser = argparse.ArgumentParser(description="独立执行服务，启动和重启均默认暂停")
    commands = parser.add_subparsers(dest="action", required=True)
    start = commands.add_parser("serve", help="前台运行，等待本机控制命令")
    start.add_argument("--workdir", required=True, type=Path)
    start.add_argument("--legacy-dir", required=True, type=Path)
    start.add_argument("--expected-cron", required=True)
    runner = start.add_mutually_exclusive_group(required=True)
    runner.add_argument("--simulate", action="store_true", help="只运行内置虚构任务")
    runner.add_argument("--simulate-profiles", type=Path, metavar="DIR", help="从只读开关目录运行档案模拟任务")
    runner.add_argument("--executable", type=Path, help="固定的独立执行文件绝对路径")
    runner.add_argument("--runner-manifest", type=Path, help="二开真实执行器的构建期 manifest")
    commands.add_parser("health", help="检查服务心跳").add_argument("--workdir", required=True, type=Path)
    help_texts = ("查询状态", "申请交接", "撤销提交权", "手动提交", "等待任务结束并停服")
    for action, help_text in zip(ACTIONS, help_texts, strict=True):
        commands.add_parser(action, help=help_text).add_argument("--workdir", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == "serve":
            return serve(args)
        result = health(args.workdir) if args.action == "health" else request(args.workdir, args.action)
    except FileExistsError:
        result = {"ok": False, "reason": "already_running", "message": "执行服务已启动或目录冲突"}
    except (sqlite3.Error, OSError, ValueError) as exc:
        print("执行服务操作失败，请检查目录、计划及运行状态。错误类型为", type(exc).__name__, file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
