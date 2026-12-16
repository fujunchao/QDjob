"""只读解析发行版的批次日志。SQLite 中只保存固定字段的摘要。"""

import json
import re
import sqlite3
import threading
import time
from collections import defaultdict
from contextlib import closing
from datetime import datetime
from pathlib import Path

from runtime.run_reports import COUNTS, OUTCOMES, TRIGGERS, Batch

ISSUES = {
    "attention": "需人工处理",
    "failed": "执行失败",
    "stopped": "主动停止",
    "unresolved": "缺少任务结果",
    "blocked_users": "用户受阻",
}
TOTALS = ("started", *COUNTS, "blocked_users")
# 兼容原有采集器和容器健康检查。归档不产生常驻采集器的心跳。
LIVE_INGESTION = 1
OFFLINE_ARCHIVE = 2
STAMP = r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d"
HEADER = re.compile(rf"^={{5}} \[({STAMP})\] (手动|定时|scheduled)\s*执行.*?={{5}}\s*$")
LOCAL_ID = re.compile(r" run=([0-9a-f]{32}) =====$")
FOOTER = re.compile(rf"^===== \[({STAMP})\] 批次结束 run=([0-9a-f]{{32}}) 退出码 (-?\d{{1,10}}) =====$")
RECORD = re.compile(rf"^({STAMP})(?:[,.]\d+)? - (?:Qidian - )?(?:INFO|WARNING|ERROR|CRITICAL) - (.*)$")
EXIT = re.compile(r"^定时任务(?:完成|失败)[：:]\s*退出码\s+(-?\d{1,10})$")


def _lines(path):
    # 写到一半的末行留到下一轮读取。限制单行长度，忽略超长调试输出。
    limit = 64 * 1024
    with path.open("rb") as stream:
        while chunk := stream.readline(limit):
            if not chunk.endswith(b"\n"):
                while chunk and not chunk.endswith(b"\n"):
                    chunk = stream.readline(limit)
                continue
            yield chunk.decode("utf-8-sig", errors="replace").rstrip("\r\n")


def _files(directory, name):
    # 支持按日期或序号轮转的文件，只接受这两类日志。
    pattern = re.compile(re.escape(name) + r"(?:\.(?:\d{4}-\d\d-\d\d|\d+))?$")
    paths = [
        p
        for p in directory.glob(name + "*")
        if pattern.fullmatch(p.name) and not p.is_symlink() and p.is_file()
    ]

    def rotation_key(path):
        # 复制或恢复后修改时间不再可靠。日期升序、序号降序，当前文件始终最后读。
        if path.name == name:
            return 2, 0
        suffix = path.name[len(name) + 1 :]
        if suffix.isdecimal():
            return 1, -int(suffix)
        return 0, suffix

    return sorted(paths, key=rotation_key)


def _evidence(paths):
    """每条结束记录只与同一个调度线程中尚未结束的触发记录配对。"""
    pending = None
    proofs = defaultdict(list)
    for path in paths:
        for line in _lines(path):
            match = RECORD.match(line)
            if not match:
                continue
            stamp, message = match.groups()
            if message.startswith(("进程内定时调度已启动", "定时调度线程异常")):
                pending = None
            elif message.startswith("定时任务触发"):
                pending = stamp
            elif message.startswith(("定时任务完成", "定时任务失败")):
                result = EXIT.match(message)
                if result and pending and stamp >= pending:
                    proofs[pending].append((stamp, int(result[1])))
                pending = None
    return proofs


def _batches(path):
    current = None
    for line in _lines(path):
        head = HEADER.match(line)
        if head:
            if current:
                yield current
            try:
                datetime.fromisoformat(head[1])
            except ValueError:
                current = None
                continue
            local = LOCAL_ID.search(line)
            batch = Batch()
            if local and line[:local.start()].endswith(" 执行 模拟"):
                batch.simulation = True
            current = (
                head[1],
                "manual" if head[2] == "手动" else "scheduled",
                batch,
                local[1] if local else None,
                None,
            )
        elif current:
            footer = FOOTER.fullmatch(line)
            if footer:
                if footer[2] == current[3] and footer[1] >= current[0]:
                    yield (*current[:4], (footer[1], int(footer[3])))
                    current = None
                else:
                    current[2].issues.add("记录冲突")
                continue
            record = RECORD.match(line)
            if record:
                current[2].accept(record[2])
    if current:
        yield current


class RunHistory:
    @classmethod
    def readonly(cls, database):
        return cls(database, None, read_only=True)

    def __init__(self, database, source, *, read_only=False):
        self.database = Path(database)
        self.source = Path(source) if source else None
        self.lock = threading.Lock()
        self._snapshot = None
        self.warning = ""
        self.read_only = read_only
        if read_only:
            return
        with closing(sqlite3.connect(self.database)) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS ingestion (id INTEGER PRIMARY KEY, updated REAL, warning TEXT)"
            )
            conn.execute("""CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, started TEXT NOT NULL, trigger TEXT NOT NULL,
                outcome TEXT NOT NULL, report TEXT NOT NULL)""")

            conn.execute("CREATE TABLE IF NOT EXISTS notices (id TEXT PRIMARY KEY, status TEXT NOT NULL)")

    def _refresh(self, conn):
        if self.source is None:
            return
        files = _files(self.source, "manual_run.log")
        evidence = _files(self.source, "webui.log")
        if not files:
            self.warning = "未找到运行日志，当前只展示已保存的记录。"
            self._snapshot = None
            return
        stats = {p: p.stat() for p in files + evidence}
        snapshot = {p: (s.st_ino, s.st_size, s.st_mtime_ns) for p, s in stats.items()}
        if snapshot == self._snapshot:
            return
        proofs = _evidence(evidence)
        found = recognized = 0
        for path in files:
            seen = set()
            for stamp, source, batch, local_id, proof in _batches(path):
                found += 1
                if batch.users or batch.tasks or batch.issues or batch.empty_simulation:
                    recognized += 1
                finished, code = None, None
                if proof:
                    finished, code = proof
                elif source == "scheduled" and not local_id and len(proofs[stamp]) == 1:
                    finished, code = proofs[stamp][0]
                run_id = local_id or stamp.translate(str.maketrans("", "", "-: ")) + "-" + source
                previous = conn.execute("SELECT report FROM runs WHERE id=?", (run_id,)).fetchone()
                old = json.loads(previous[0]) if previous else None
                if local_id and old and old.get("simulation"):
                    batch.simulation = True  # 日志轮转或残缺副本不能撤销同一批次的模拟标记。
                # 文件轮转后保留已确认的结果。同一文件同秒重复启动无法可靠拆分。
                if run_id in seen or (not local_id and len(proofs[stamp]) > 1 and source == "scheduled"):
                    batch.issues.add("记录冲突")
                    finished, code = None, None
                elif old:
                    if "记录冲突" in old["issues"]:
                        batch.issues.add("记录冲突")
                    if finished is None:
                        finished, code = old["finished_at"], old["exit_code"]
                seen.add(run_id)
                report = batch.report("closed" if finished else "uncertain", code)
                # 同一批日志可能被截断或复制到轮转文件，不用短副本覆盖更完整的明细。
                if (
                    old
                    and "记录冲突" not in report["issues"]
                    and (
                        len(report["tasks"]) < len(old["tasks"])
                        or (
                            len(report["tasks"]) == len(old["tasks"])
                            and report["unresolved"] > old["unresolved"]
                        )
                    )
                ):
                    continue
                report.update(id=run_id, started_at=stamp, trigger=source, finished_at=finished)
                if report == old:
                    continue
                conn.execute(
                    "INSERT OR REPLACE INTO runs VALUES (?,?,?,?,?)",
                    (run_id, stamp, source, report["outcome"], json.dumps(report, ensure_ascii=False)),
                )
        conn.commit()
        self.warning = ""
        if not found and any(stats[p].st_size for p in files):
            self.warning = "未识别批次头，请检查日志格式。"
        elif found and not recognized:
            self.warning = "未识别任务记录，请检查日志格式或等待采集完成。"
        self._snapshot = snapshot

    def sync(self, *, archive=False):
        """常驻采集更新心跳，单次源码演练只记录归档时间。"""
        if self.read_only:
            raise ValueError("只读历史库不能采集日志")
        with self.lock, closing(sqlite3.connect(self.database)) as conn:
            self._refresh(conn)
            with conn:
                mode = OFFLINE_ARCHIVE if archive else LIVE_INGESTION
                previous = LIVE_INGESTION if archive else OFFLINE_ARCHIVE
                conn.execute("DELETE FROM ingestion WHERE id=?", (previous,))
                conn.execute("INSERT OR REPLACE INTO ingestion VALUES (?,?,?)", (mode, time.time(), self.warning))

    def _connection(self):
        if self.read_only:
            return sqlite3.connect(self.database.resolve().as_uri() + "?mode=ro", uri=True)
        return sqlite3.connect(self.database)

    def query(self, *, day="", trigger="", outcome="", issue="", page=1, limit=25):
        if not (1 <= page <= 1000000 and 1 <= limit <= 100):
            raise ValueError("分页参数无效")
        if (trigger and trigger not in TRIGGERS) or (outcome and outcome not in OUTCOMES):
            raise ValueError("筛选条件无效")
        if day and datetime.strptime(day, "%Y-%m-%d").strftime("%Y-%m-%d") != day:
            raise ValueError("日期无效")
        clauses, args = [], []
        for clause, value in [
            ("substr(started,1,10)=?", day),
            ("trigger=?", trigger),
            ("outcome=?", outcome),
        ]:
            if value:
                clauses.append(clause)
                args.append(value)
        if issue:
            if issue not in ISSUES:
                raise ValueError("任务问题类型无效")
            clauses.append("json_extract(report, ?) > 0")
            args.append("$." + issue)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self.lock, closing(self._connection()) as conn:
            try:
                if self.read_only:
                    row = conn.execute(
                        "SELECT id, updated, warning FROM ingestion WHERE id IN (?,?) ORDER BY id LIMIT 1",
                        (LIVE_INGESTION, OFFLINE_ARCHIVE),
                    ).fetchone()
                    self.warning = (
                        row[2]
                        if row and (row[0] == OFFLINE_ARCHIVE or time.time() - row[1] < 120)
                        else "采集进程未及时更新，当前只展示已保存的记录。"
                    )
                else:
                    self._refresh(conn)
            except OSError:
                conn.rollback()
                self._snapshot = None
                self.warning = "日志暂时无法读取，当前只展示已保存的记录。"
            # 先对所有匹配的批次做汇总，再分页读取明细。列名来自固定的统计项。
            sums = ",".join(f"COALESCE(SUM(json_extract(report, '$.{key}')),0)" for key in TOTALS)
            conn.execute("BEGIN")
            total, *values = conn.execute("SELECT count(*)," + sums + " FROM runs" + where, args).fetchone()
            rows = conn.execute(
                "SELECT report FROM runs" + where + " ORDER BY started DESC, id DESC LIMIT ? OFFSET ?",
                [*args, limit, (page - 1) * limit],
            )
            items = [json.loads(row[0]) for row in rows]
            return {
                "items": items,
                "warning": self.warning,
                "total": total,
                "totals": dict(zip(TOTALS, values, strict=True)),
                "page": page,
                "limit": limit,
                "previews": [notice for report in items if (notice := _notice(report))],
            }

    def previews(self):
        page = self.query(limit=100)
        notices = page["previews"]
        while page["page"] * page["limit"] < page["total"]:
            page = self.query(page=page["page"] + 1, limit=100)
            notices.extend(page["previews"])
        return notices

    def deliver(self, send):
        """显式传入发送函数才会投递。先登记，异常或重启后不自动重发。"""
        if self.read_only:
            raise ValueError("只读模式只能预览通知")
        counts = {"sent": 0, "errors": 0}
        with closing(sqlite3.connect(self.database)) as conn:
            for notice in self.previews():
                with conn:
                    claimed = conn.execute(
                        "INSERT OR IGNORE INTO notices VALUES (?, 'pending')", (notice["id"],)
                    )
                if not claimed.rowcount:
                    continue
                try:
                    result = send(notice)
                    failed = result is False or isinstance(result, dict) and result.get("success") is False
                except Exception:  # noqa: BLE001 - 外部通知失败不能影响任务记录
                    failed = True
                status = "errors" if failed else "sent"
                counts[status] += 1
                with conn:
                    conn.execute("UPDATE notices SET status=? WHERE id=?", (status, notice["id"]))
        return counts


def _notice(report):
    if report.get("simulation"):
        return None  # 离线演练无通知预览，也不进入发送队列。
    reasons = [t["reason"] for t in report["tasks"] if t["status"] in ("failed", "attention", "stopped")]
    reasons.extend(item["reason"] for item in report["blocked"])
    if report["process"] == "error":
        reasons.append("进程异常退出")
    reasons.extend(i for i in report["issues"] if i not in ("缺少结束记录",))
    if not reasons:
        return None
    text = f"{report['started_at']} · {TRIGGERS[report['trigger']]} · 已完成 {report['completed']}/{report['started']}"
    return {"id": report["id"], "text": text + " · " + "、".join(dict.fromkeys(reasons))}
