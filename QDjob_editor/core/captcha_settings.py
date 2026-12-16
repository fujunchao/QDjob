"""验证码视觉接口设置的纯函数：读取、校验并写回 config.json 的 captcha_service。

不依赖全局工作目录，供原版编辑器 WebUI 与真实执行器管理端共用，保证两处
校验规则、密钥留空保留旧值与不回显行为完全一致。真实执行器管理端用它直接
读写运行目录的 config.json；保存时只替换 captcha_service，其余字段原样保留。
"""

from __future__ import annotations

import json

from qdjob_config_file import update_json_file

DEFAULT_VISION_TIMEOUT = 150


def default_settings():
    return {
        "vision_base": "",
        "vision_model": "",
        "vision_timeout": DEFAULT_VISION_TIMEOUT,
        "vision_key_set": False,
    }


def settings_view(cfg):
    """从配置对象提取可安全返回给页面的验证码设置（不含明文密钥）。"""
    svc = cfg.get("captcha_service") if isinstance(cfg, dict) else None
    if not isinstance(svc, dict):
        svc = {}
    try:
        timeout = int(svc.get("vision_timeout") or DEFAULT_VISION_TIMEOUT)
    except (TypeError, ValueError):
        timeout = DEFAULT_VISION_TIMEOUT
    return {
        "vision_base": str(svc.get("vision_base") or ""),
        "vision_model": str(svc.get("vision_model") or ""),
        "vision_timeout": timeout,
        "vision_key_set": bool(str(svc.get("vision_key") or "").strip()),
    }


def load_config_file(path):
    """读取原始 config.json：不存在返回 None；无法读取/解析/不是对象抛 ValueError。"""
    try:
        with open(path, "r", encoding="utf-8") as stream:
            text = stream.read()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ValueError("无法读取运行配置 config.json") from exc
    if not text.strip():
        raise ValueError("运行配置 config.json 为空或无法解析")
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("运行配置 config.json 无法解析") from exc
    if not isinstance(data, dict):
        raise ValueError("运行配置 config.json 格式错误")
    return data


def apply_settings(cfg, payload):
    """校验页面提交并返回更新后的新配置对象；不写盘、不修改入参。

    校验规则与旧 WebUI 的验证码设置保持一致：vision_base 与 vision_model
    必须同时为空或同时填写；vision_key 留空沿用旧值，clear_vision_key 可清空。
    """
    if not isinstance(payload, dict):
        raise ValueError("请求格式错误")
    svc = cfg.get("captcha_service") if isinstance(cfg, dict) else None
    if not isinstance(svc, dict):
        svc = {}

    base = str(payload.get("vision_base", svc.get("vision_base", "")) or "").strip().rstrip("/")
    model = str(payload.get("vision_model", svc.get("vision_model", "")) or "").strip()
    if len(base) > 500 or len(model) > 200:
        raise ValueError("视觉 API 地址或模型名过长")
    if base and not (base.startswith("http://") or base.startswith("https://")):
        raise ValueError("视觉 API 地址必须以 http:// 或 https:// 开头")
    if bool(base) != bool(model):
        raise ValueError("视觉 API 地址和模型名需同时填写")
    try:
        timeout = int(payload.get("vision_timeout", svc.get("vision_timeout", DEFAULT_VISION_TIMEOUT)))
    except (TypeError, ValueError):
        raise ValueError("视觉接口超时时间必须为 1-600 的整数") from None
    if not (1 <= timeout <= 600):
        raise ValueError("视觉接口超时时间必须为 1-600 的整数")

    old_key = str(svc.get("vision_key") or "")
    if payload.get("clear_vision_key"):
        new_key = ""
    else:
        given = str(payload.get("vision_key") or "").strip()
        new_key = given or old_key

    updated = dict(cfg) if isinstance(cfg, dict) else {}
    updated["captcha_service"] = {
        "vision_base": base,
        "vision_model": model,
        "vision_timeout": timeout,
        "vision_key": new_key,
    }
    return updated


def write_config_file(path, cfg):
    """锁定后只替换 captcha_service，合并执行器可能已经写入的其它字段。"""
    captcha_service = cfg.get("captcha_service")

    def replace_settings(current):
        current["captcha_service"] = captcha_service
        return current

    return update_json_file(path, replace_settings)
