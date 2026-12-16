"""手动和定时共用的执行记录。独立进程负责等待退出并回写结果。"""

import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path

RUN_STATE_FILE = ".qdjob_run.json"
DATABASE = ".qdjob-execution.sqlite3"
BUSY = {"ok": False, "reason": "busy", "message": "已有任务运行中或上一次结果未确认"}
UNCERTAIN = {
    "ok": False,
    "reason": "unknown",
    "message": "启动结果未确认，请检查执行记录，勿重复提交",
}
START_ERROR = {
    "ok": False,
    "reason": "start_error",
    "message": "启动失败，请检查运行目录和执行文件",
}
INVALID_SIMULATION = {"ok": False, "reason": "invalid_simulation", "message": "模拟任务开关缺失或无效，已暂停"}


def _supervisor_lock(directory):
    from runtime.local_files import process_lock

    # 锁释放仅代表监督结束，不能由此推断任务已退出。
    return process_lock(directory / ".qdjob-execution.lock")


def _stamp(timestamp):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(timestamp))


class ExecutionGate:
    """未收到确定的结果时保留在途记录，禁止抢占和自动补跑。"""

    def __init__(
        self,
        workdir,
        command,
        clock=time.time,
        *,
        simulation_dir=None,
        runtime_dir=None,
        environment=None,
        log=None,
        runner=None,
    ):
        self.workdir = Path(workdir).resolve()
        self.simulation_dir = os.fspath(simulation_dir) if simulation_dir is not None else None
        self.command = [os.fspath(part) for part in command]
        self.clock = clock
        self.runtime_dir = Path(runtime_dir).resolve() if runtime_dir is not None else self.workdir
        # 真实 runner 传入完整的最小环境；旧模拟/调用方保持继承进程环境。
        self.environment = dict(environment) if environment is not None else None
        self.runner = dict(runner) if runner is not None else None
        self.log = Path(log).resolve() if log is not None else self.workdir / "logs" / "manual_run.log"
        self.marker = self.workdir / RUN_STATE_FILE
        self.db = self.workdir / DATABASE
        self.workdir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.log.parent.mkdir(exist_ok=True, parents=True)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS executions ("
                "id TEXT PRIMARY KEY, minute INTEGER UNIQUE, state TEXT, exit_code INTEGER)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS execution_meta ("
                "id TEXT PRIMARY KEY, runner TEXT)"
            )

    def status(self, run_id=None):
        with closing(sqlite3.connect(self.db)) as conn:
            query = "SELECT id, state, exit_code FROM executions"
            if run_id:
                row = conn.execute(query + " WHERE id=?", (run_id,)).fetchone()
            else:
                row = conn.execute(query + " ORDER BY rowid DESC LIMIT 1").fetchone()
            if row and row[1] == "running":
                with _supervisor_lock(self.workdir) as free:
                    if free:
                        # 排除读取期间监督进程已经正常写完并释放锁的情况。
                        row = conn.execute(query + " WHERE id=?", (row[0],)).fetchone()
                        if row[1] == "running":
                            return {
                                "id": row[0],
                                "state": "unknown",
                                "running": False,
                                "exit_code": None,
                            }
        if not row or (not run_id and row[1] != "running" and self.marker.exists()):
            return {
                "state": "unknown" if run_id or self.marker.exists() else "idle",
                "running": False,
            }
        result = {
            "id": row[0],
            "state": row[1],
            "exit_code": row[2],
            "running": row[1] == "running",
        }
        with closing(sqlite3.connect(self.db)) as conn:
            meta = conn.execute("SELECT runner FROM execution_meta WHERE id=?", (row[0],)).fetchone()
        if meta:
            try:
                result["runner"] = json.loads(meta[0])
            except (TypeError, ValueError):
                pass
        return result

    def wait(self, run_id, timeout=None):
        deadline = time.monotonic() + timeout if timeout is not None else None
        while True:
            result = self.status(run_id)
            if not result["running"] or (deadline is not None and time.monotonic() >= deadline):
                return result
            time.sleep(0.1)

    def submit(self, trigger, *, revision=None, expected_minute=None):
        if trigger not in ("manual", "scheduled") or not self.command:
            raise ValueError("无效的触发来源或执行命令")
        # 常规启动由监督进程在取得写锁后读取实际时间，只有演练才传递模拟时钟。
        timestamp = self.clock() if self.clock is not time.time else None
        options = {
            "runtime_dir": os.fspath(self.runtime_dir),
            "env": self.environment,
            "log": os.fspath(self.log),
            "runner": self.runner,
        }
        request = json.dumps([
            self.command, trigger, timestamp, revision, expected_minute, self.simulation_dir, options,
        ], ensure_ascii=False).encode("utf-8")
        compiled = getattr(sys.modules.get("__main__"), "__compiled__", False) or getattr(
            sys, "frozen", False
        )
        args = (
            [sys.executable, "--execution-worker"] if compiled else [sys.executable, "-I", "-B", __file__]
        )
        try:
            proc = subprocess.Popen(
                args,
                cwd=self.workdir,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=os.name != "nt",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            return START_ERROR.copy()
        received = threading.Event()
        reply = UNCERTAIN.copy()

        def collect_receipt():
            # 线程只接收一次启动回执、回收监督进程。管理端退出不会中断结果写入。
            nonlocal reply
            try:
                with proc.stdin:
                    proc.stdin.write(request)
                with proc.stdout:
                    reply = json.loads(proc.stdout.readline())
            except (OSError, ValueError):
                pass
            finally:
                received.set()
                proc.wait()

        threading.Thread(target=collect_receipt, daemon=True, name=f"qdjob-receipt-{proc.pid}").start()
        return reply if received.wait(10) else UNCERTAIN.copy()

    def _supervise(self, trigger, revision, notify, expected_minute=None):
        from runtime.handover import check_submission

        run_id = uuid.uuid4().hex
        with _supervisor_lock(self.workdir) as acquired:
            if not acquired:
                return notify(BUSY)
            with closing(sqlite3.connect(self.db)) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                started = self.clock()
                epoch = time.monotonic()
                minute = int(started // 60)
                if expected_minute is not None and minute != expected_minute:
                    return notify({"ok": False, "reason": "expired", "message": "已跨分钟，放弃本次触发"})
                denied = check_submission(conn, revision, trigger, started)
                if denied:
                    return notify(denied)
                if (
                    self.marker.exists()
                    or conn.execute("SELECT 1 FROM executions WHERE state='running'").fetchone()
                ):
                    return notify(BUSY)
                if conn.execute("SELECT 1 FROM executions WHERE minute=?", (minute,)).fetchone():
                    return notify(
                        {
                            "ok": False,
                            "reason": "duplicate",
                            "message": "本分钟已启动过任务",
                        }
                    )
                payload = None
                if self.simulation_dir is not None:
                    from runtime.simulator import simulation_input

                    try:
                        payload = simulation_input(self.simulation_dir, started)
                    except (ValueError, OSError, RecursionError):
                        return notify(INVALID_SIMULATION)
                conn.execute(
                    "INSERT INTO executions VALUES (?,?,'running',NULL)",
                    (run_id, minute),
                )
                if self.runner is not None:
                    conn.execute(
                        "INSERT OR REPLACE INTO execution_meta VALUES (?,?)",
                        (run_id, json.dumps(self.runner, ensure_ascii=False, sort_keys=True)),
                    )
            kind = "手动" if trigger == "manual" else "定时"
            try:
                log = self.log.open("ab", buffering=0)
                try:
                    child = subprocess.Popen(
                        self.command,
                        cwd=self.runtime_dir,
                        stdin=subprocess.PIPE if payload is not None else subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        env=self.environment,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                except (OSError, ValueError):
                    log.close()
                    raise
            except (OSError, ValueError):
                self._finish(run_id, "start_error", None)
                return notify(START_ERROR)
            if payload is not None:
                try:
                    with child.stdin:
                        child.stdin.write(payload)
                except BrokenPipeError:
                    pass  # 子进程提前退出，仍按实际退出码收尾。
            marker = {"pid": child.pid, "started": started, "id": run_id}
            try:
                with self.marker.open("x", encoding="utf-8") as stream:
                    json.dump(marker, stream)
            except OSError:
                pass  # 兼容原编辑器的进程提示，互斥仍由数据库和进程锁保证。
            notify(
                {
                    "ok": True,
                    "id": run_id,
                    "message": "已启动 QDjob",
                    "data": {"pid": child.pid, "id": run_id},
                }
            )
            try:
                # 只有成功启动后才写批次头，输出暂存在管道中，避免任务首行抢在头部之前。
                with log, child.stdout:
                    # 子进程可能来不及输出首行。批次头本身就要标明演练，避免被当作真实异常通知。
                    label = " 模拟" if payload is not None else ""
                    log.write(f"\n===== [{_stamp(started)}] {kind} 执行{label} run={run_id} =====\n".encode())
                    while chunk := child.stdout.read1(65536):
                        log.write(chunk)
                    code = child.wait()
                    finished = _stamp(started + (time.monotonic() - epoch))
                    log.write(f"\n===== [{finished}] 批次结束 run={run_id} 退出码 {code} =====\n".encode())
            except OSError:
                code = child.wait()
            try:
                if json.loads(self.marker.read_text(encoding="utf-8")) == marker:
                    self.marker.unlink()
            except (OSError, ValueError):
                pass  # 无法核实归属的标记保留给运维人员。
            self._finish(run_id, "closed", code)

    def _finish(self, run_id, state, code):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute(
                "UPDATE executions SET state=?, exit_code=? WHERE id=?",
                (state, code, run_id),
            )


def worker_main():
    """通过父进程的私有管道收发一次启动请求，不开网络监听。"""

    def notify(result):
        try:
            os.write(1, (json.dumps(result) + "\n").encode("ascii"))
        except OSError:
            pass  # 管理端可能已退出，仍需等待任务结束。

    request = json.load(sys.stdin.buffer)
    if len(request) == 5:  # 兼容原来的无输入请求。
        request.extend([None, None])
    elif len(request) == 6:
        request.append(None)
    if len(request) != 7:
        raise ValueError("无效的启动请求")
    command, trigger, timestamp, revision, expected_minute, simulation_dir, options = request
    if trigger not in ("manual", "scheduled") or not isinstance(command, list) or not command:
        raise ValueError("无效的启动请求")
    options = {} if options is None else options
    if not isinstance(options, dict) or not set(options).issubset({"runtime_dir", "env", "log", "runner"}):
        raise ValueError("无效的执行选项")
    clock = time.time if timestamp is None else lambda: timestamp
    gate = ExecutionGate(
        Path.cwd(),
        command,
        clock=clock,
        simulation_dir=simulation_dir,
        runtime_dir=options.get("runtime_dir"),
        environment=options.get("env"),
        log=options.get("log"),
        runner=options.get("runner"),
    )
    gate._supervise(trigger, revision, notify, expected_minute)


if __name__ == "__main__":
    # 隔离解释器只加入受信的项目包目录，不搜索任务的工作目录。
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    worker_main()
