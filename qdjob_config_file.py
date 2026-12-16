"""真实执行器与管理端共用的配置文件锁及原子更新。"""

from __future__ import annotations

import json
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def _exclusive_lock(path: Path):
    """通过相邻锁文件协调不同容器/进程对同一配置的读改写。"""
    lock_path = Path(str(path) + ".lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    stream = os.fdopen(fd, "a+b")
    try:
        if os.name == "nt":
            import msvcrt

            stream.seek(0, os.SEEK_END)
            if stream.tell() == 0:
                stream.write(b"\0")
                stream.flush()
            while True:
                stream.seek(0)
                try:
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.05)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        if os.name == "posix":
            os.fchmod(stream.fileno(), 0o600)
        yield
    finally:
        try:
            if os.name == "nt":
                import msvcrt

                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        finally:
            stream.close()


def _read_config(path: Path) -> dict:
    if path.is_symlink() or not path.is_file():
        raise ValueError("运行配置必须是普通文件")
    with path.open("r", encoding="utf-8") as stream:
        value = json.load(stream)
    if not isinstance(value, dict):
        raise ValueError("运行配置必须是 JSON 对象")
    return value


def _atomic_write(path: Path, config: dict) -> None:
    fd, temp_name = tempfile.mkstemp(prefix=".tmp-config-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            if os.name == "posix":
                os.fchmod(stream.fileno(), 0o600)
            json.dump(config, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    finally:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass


def update_json_file(path, update):
    """在锁内读取最新 JSON、合并一次更新并原子写回，返回写入后的对象。"""
    path = Path(path)
    with _exclusive_lock(path):
        config = _read_config(path)
        updated = update(config)
        if updated is None:
            return config
        if not isinstance(updated, dict):
            raise TypeError("运行配置更新函数必须返回 JSON 对象")
        _atomic_write(path, updated)
        return updated
