"""
访问口令的存储与校验。

- 口令以 Werkzeug 哈希形式保存在工作目录的 `.webui_auth.json`
- 优先级（由 web_editor 决定）：启动参数 > 环境变量 > 本文件
"""

import json
import os

from core import web_config as wc
from werkzeug.security import check_password_hash, generate_password_hash

AUTH_FILE = ".webui_auth.json"
MANAGE_AUTH_FILE = ".manage_auth.json"
MIN_LENGTH = 12


def auth_path():
    return os.path.join(wc.get_workdir(), AUTH_FILE)


def load_auth(path=None):
    try:
        with open(path or auth_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("hash"):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def has_password(path=None):
    return bool(load_auth(path).get("hash"))


def set_password(password, *, create_only=False, path=None):
    if not password or len(password) < MIN_LENGTH:
        raise ValueError(f"口令长度至少为 {MIN_LENGTH} 位")
    data = {"hash": generate_password_hash(password)}
    path = os.fspath(path or auth_path())
    if create_only:
        # 首次初始化使用互斥创建，避免同时启动的配置命令覆盖已有口令。
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def clear_password():
    path = auth_path()
    if os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


def verify(password, path=None):
    data = load_auth(path)
    if not data.get("hash"):
        return False
    try:
        return check_password_hash(data["hash"], password or "")
    except Exception:  # noqa: BLE001
        return False
