"""独立工作目录中的软件版本覆盖表与本地档案。"""

import json
from contextlib import contextmanager
from pathlib import Path

from runtime.local_files import atomic_write_json, process_lock

BUILTIN = Path(__file__).resolve().parents[1] / "versions.json"
RESERVED = (
    "config.json",
    "cookies",
    "devices.json",
    "crontab.txt",
    ".webui_auth.json",
    "reports.sqlite3",
    ".qdjob-execution.sqlite3",
)


def _text(value, label, limit=40):
    if not isinstance(value, str) or not value.isprintable() or not 1 <= len(value.strip()) <= limit:
        raise ValueError(f"{label}应为 1 至 {limit} 个可打印字符")
    return value.strip()


def _number(value, label):
    if type(value) is int:
        value = str(value)
    value = _text(value, label, 20)
    if not value.isascii() or not value.isdigit():
        raise ValueError(f"{label}应为数字")
    return value


def _key(version, code):
    return _text(version, "版本号"), _number(code, "版本编号")


def _version_key(row):
    return _key(row["version"], row["versioncode"])


def _note(value):
    if not isinstance(value, str) or len(value) > 500:
        raise ValueError("备注应为不超过 500 字的文本")
    value.encode("utf-8")
    return value


def _profile(row):
    version = row.get("version")
    if version is not None:
        name, code = _version_key(version)
        version = dict(version=name, versioncode=code)
    if "tasks" in row:
        tasks = row["tasks"]
        from core.web_config import TASK_NAMES

        if not isinstance(tasks, dict) or any(
            name in TASK_NAMES and type(enabled) is not bool for name, enabled in tasks.items()
        ):
            raise ValueError("任务开关无效")
    return dict(name=_text(row["name"], "档案名称"), note=_note(row.get("note", "")), version=version)


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("JSON 字段重复")
    return obj


def _load(path):
    """保留整份文件供写回。索引指向同一份记录，避免更新到另一次读取的副本。"""
    field = path.stem
    if path.is_symlink():
        raise ValueError(f"{path.name} 不能为符号链接")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_object)
        # 包括尚未识别的扩展字段，确保可以用标准 JSON 和 UTF-8 原样写回。
        json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
        rows = data[field]
        if not isinstance(rows, list):
            raise ValueError
        index = {}
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError
            if field == "versions":
                key = _version_key(row)
                _number(row.get("sdkversion", "401"), "SDK 版本")
            else:
                key = _profile(row)["name"]
            if key in index:
                raise ValueError
            index[key] = row
        return data, index
    except FileNotFoundError:
        if path == BUILTIN:
            raise ValueError("找不到内置 versions.json") from None
        return {field: []}, {}
    except (ValueError, KeyError, TypeError, RecursionError):
        raise ValueError(f"{path.name} 内容损坏或有重复记录，原文件已保留") from None


class ProfileStore:
    def __init__(self, workdir, *, simulation_dir=None):
        directory = Path(workdir).resolve()
        if directory == BUILTIN.parent or any((directory / name).exists() or (directory / name).is_symlink() for name in RESERVED):
            raise ValueError("请为档案选择独立目录，不能使用源码、原版或服务的数据目录")
        self.catalog = directory / "versions.json"
        self.archives = directory / "profiles.json"
        self.simulation_file = None
        if simulation_dir:
            shared = Path(simulation_dir)
            if not shared.is_absolute() or shared.is_symlink() or not shared.is_dir():
                raise ValueError("请为模拟任务开关选择独立的绝对路径目录")
            shared = shared.resolve()
            if shared.is_relative_to(directory) or directory.is_relative_to(shared):
                raise ValueError("请为模拟任务开关选择独立的绝对路径目录")
            self.simulation_file = shared / "tasks.json"
            with self._locked():
                if any(p != self.simulation_file and not p.name.startswith(".tmp_") for p in shared.iterdir()):
                    raise ValueError("开关目录中存在其他文件，请使用专用演练目录")
                # 重启时从普通档案重建。损坏的档案不能继续供给旧开关。
                try:
                    data, _ = _load(self.archives)
                    self._publish(data)
                except (ValueError, OSError):
                    self.simulation_file.unlink(missing_ok=True)
                    raise

    def _publish(self, data):
        from core.web_config import MAX_USERS

        if len(data["profiles"]) > MAX_USERS:
            raise ValueError(f"最多模拟 {MAX_USERS} 个普通档案")
        users = [{"tasks": self._tasks(row)} for row in data["profiles"]]
        atomic_write_json(self.simulation_file, {"simulation": True, "users": users})

    def _save_profiles(self, data):
        if not self.simulation_file:
            atomic_write_json(self.archives, data)
            return
        # 两次替换均在档案锁内完成。发布失败时恢复档案，不能让页面误报保存成功。
        previous = _load(self.archives)[0] if self.archives.exists() else None
        atomic_write_json(self.archives, data)
        try:
            self._publish(data)
        except (OSError, ValueError):
            if previous is None:
                self.archives.unlink()
            else:
                atomic_write_json(self.archives, previous)
            raise

    @contextmanager
    def _locked(self):
        # 版本关联、备份及恢复都需要跨两张表互斥。
        directory = self.archives.parent
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock = directory / ".profiles.lock"
        if lock.is_symlink():
            raise ValueError("锁文件不能为符号链接")
        with process_lock(lock) as acquired:
            if not acquired:
                raise ValueError("档案写入中，请稍后重试")
            yield

    @contextmanager
    def _edit(self, path):
        with self._locked():
            data, rows = _load(path)
            yield data, rows
            if path == self.archives:
                self._save_profiles(data)
            else:
                atomic_write_json(path, data)

    def versions(self):
        merged = {}
        for path in (BUILTIN, self.catalog):
            _, rows = _load(path)
            for key, row in rows.items():
                source = "builtin" if path == BUILTIN else ("override" if key in merged else "local")
                merged[key] = dict(
                    version=key[0],
                    versioncode=key[1],
                    sdkversion=_number(row.get("sdkversion", "401"), "SDK 版本"),
                    source=source,
                )
        return list(merged.values())

    def save_version(self, version, code, sdk):
        key = _key(version, code)
        sdk = _number(sdk, "SDK 版本")
        with self._edit(self.catalog) as (data, rows):
            row = rows.get(key)
            if row is None:
                row = dict(version=key[0], versioncode=key[1])
                data["versions"].append(row)
            row["sdkversion"] = sdk

    def delete_version(self, version, code):
        key = _key(version, code)
        with self._edit(self.catalog) as (data, rows):
            if key not in rows:
                raise ValueError("本地版本或覆盖项不存在")
            _, builtin = _load(BUILTIN)
            if key not in builtin and any(
                p["version"] and _version_key(p["version"]) == key for p in self.profiles()
            ):
                raise ValueError("版本仍有关联档案，请先解除关联或更换版本")
            data["versions"].remove(rows[key])

    def profiles(self):
        _, rows = _load(self.archives)
        return [_profile(row) for row in rows.values()]

    @staticmethod
    def _tasks(row):
        from core.web_config import TASK_NAMES

        stored = row.get("tasks", {})
        return {name: stored.get(name, True) for name in TASK_NAMES}

    def settings(self):
        """同一快照中的普通字段和已知任务，避免导出额外字段。"""
        _, rows = _load(self.archives)
        return [dict(_profile(row), tasks=self._tasks(row)) for row in rows.values()]

    def can_restore(self):
        return not any(p.exists() or p.is_symlink() for p in (self.catalog, self.archives))

    def snapshot(self):
        """两张表在同一把锁内读取，既可用于页面，也可用于备份。"""
        with self._locked():
            return self.settings(), self.versions()

    def check_simulation_backup(self):
        """停服备份按原字节保留普通设置，遇到扩展字段时拒绝整份复制。"""
        from core.web_config import MAX_USERS, TASK_NAMES

        data, profiles = _load(self.archives)
        catalog, versions = _load(self.catalog)
        if set(data) != {"profiles"} or set(catalog) != {"versions"} or len(profiles) > MAX_USERS:
            raise ValueError("仅支持独立模拟管理端的普通档案和版本表")
        if any(set(row) - {"version", "versioncode", "sdkversion"} for row in versions.values()):
            raise ValueError("本地版本表含额外字段")
        available = versions.keys() | _load(BUILTIN)[1].keys()
        for row in profiles.values():
            if set(row) - {"name", "note", "version", "tasks"} or set(row.get("tasks", {})) - set(TASK_NAMES):
                raise ValueError("普通档案含额外字段")
            version = row.get("version")
            if version is not None and (set(version) != {"version", "versioncode"} or _version_key(version) not in available):
                raise ValueError("档案关联版本无效")
        return {"profiles": len(profiles), "versions": len(versions)}

    def restore(self, data):
        """只还原网页导出的普通设置，不接收文件路径、登录资料或未知字段。"""
        from core.web_config import MAX_USERS, TASK_NAMES

        if (not isinstance(data, dict) or set(data) != {"schema", "profiles", "versions"}
                or type(data["schema"]) is not int or data["schema"] != 1
                or not isinstance(data["profiles"], list) or not isinstance(data["versions"], list)):
            raise ValueError("请使用基础管理端导出的档案备份")
        if len(data["profiles"]) > MAX_USERS:
            raise ValueError(f"最多管理 {MAX_USERS} 个普通档案")
        _, builtin = _load(BUILTIN)
        versions = {}
        for row in data["versions"]:
            if (not isinstance(row, dict) or set(row) != {"version", "versioncode", "sdkversion", "source"}
                    or row["source"] not in ("local", "override")):
                raise ValueError("备份中的本地版本字段无效")
            key = _version_key(row)
            if key in versions:
                raise ValueError("备份中有重复的本地版本")
            versions[key] = dict(version=key[0], versioncode=key[1], sdkversion=_number(row["sdkversion"], "SDK 版本"))
        profiles = {}
        for row in data["profiles"]:
            if (not isinstance(row, dict) or set(row) != {"name", "note", "version", "tasks"}
                    or not isinstance(row["tasks"], dict) or set(row["tasks"]) != set(TASK_NAMES)):
                raise ValueError("备份中的档案字段或任务名称无效")
            pair = row["version"]
            if pair is not None:
                if not isinstance(pair, dict) or set(pair) != {"version", "versioncode"}:
                    raise ValueError("备份中的档案版本无效")
                key = _version_key(pair)
                if key not in builtin and key not in versions:
                    raise ValueError("档案关联的版本不存在")
            item = _profile(row)
            if item["name"] in profiles:
                raise ValueError("备份中有同名档案")
            profiles[item["name"]] = dict(item, tasks=self._tasks(row))

        with self._locked():
            if not self.can_restore():
                raise ValueError("当前目录已有档案或版本文件，请在新的管理目录中恢复")
            # 先保存被引用的版本表。若第二次写入失败，撤销本次新建的版本表。
            atomic_write_json(self.catalog, {"versions": list(versions.values())})
            try:
                self._save_profiles({"profiles": list(profiles.values())})
            except (OSError, ValueError):
                self.catalog.unlink()
                raise

    def save_profile(self, name, *, note=None, version=..., tasks=..., create=None, limit=None):
        """命令行默认新增或修改。网页显式区分新建与更新，整份档案只写一次。"""
        name = _text(name, "档案名称")
        if tasks is not ...:
            from core.web_config import TASK_NAMES

            if not isinstance(tasks, dict) or not tasks or any(
                task not in TASK_NAMES or type(enabled) is not bool for task, enabled in tasks.items()
            ):
                raise ValueError("无效的任务名称或开关")
        with self._edit(self.archives) as (data, rows):
            row = rows.get(name)
            if row is None:
                if create is False:
                    raise ValueError("档案不存在")
                if limit is not None and len(rows) >= limit:
                    raise ValueError(f"最多管理 {limit} 个普通档案")
                row = dict(name=name, note="", version=None)
                data["profiles"].append(row)
            elif create is True:
                raise ValueError("同名档案已存在")
            if note is not None:
                row["note"] = _note(note)
            if version is None:
                row["version"] = None
            elif version is not ...:
                if not isinstance(version, (tuple, list)) or len(version) != 2:
                    raise ValueError("请同时提供版本号和版本编号")
                key = _key(*version)
                if not any(_version_key(v) == key for v in self.versions()):
                    raise ValueError("版本不存在")
                row["version"] = dict(row.get("version") or {}, version=key[0], versioncode=key[1])
            if tasks is not ...:
                row.setdefault("tasks", {}).update(tasks)
            if create is not None:
                return {"profile": _profile(row), "tasks": self._tasks(row)}

    def tasks(self, name):
        name = _text(name, "档案名称")
        _, rows = _load(self.archives)
        if name not in rows:
            raise ValueError("档案不存在")
        return self._tasks(rows[name])

    def save_tasks(self, name, changes):
        return self.save_profile(name, tasks=changes, create=False)

    def delete_profile(self, name):
        name = _text(name, "档案名称")
        with self._edit(self.archives) as (data, rows):
            if name not in rows:
                raise ValueError("档案不存在")
            data["profiles"].remove(rows[name])
