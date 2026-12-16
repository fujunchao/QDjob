"""
应用元信息（版本 / 作者 / 链接 / 声明）。

WebUI 与 GUI 共享同一份版本与作者信息，避免多处硬编码。
"""

VERSION = "v1.4.6-secondary"
AUTHOR = "JaniQuiz"
PROJECT = "QDjob"

GITHUB_URL = "https://github.com/qdjob/QDjob"
TELEGRAM_URL = "https://t.me/+6xMW_7YK0o1jMDE1"

DISCLAIMER = "本项目为个人项目，仅供学习交流使用，请勿用于非法用途，如有侵权，请联系删除。"
CAPTCHA_NOTICE = "图形验证码由本地验证码 sidecar 自动处理，无需 tokenid 或付费服务。"


def meta_dict():
    return {
        "version": VERSION,
        "author": AUTHOR,
        "project": PROJECT,
        "github": GITHUB_URL,
        "telegram": TELEGRAM_URL,
        "disclaimer": DISCLAIMER,
        "captcha_notice": CAPTCHA_NOTICE,
    }

