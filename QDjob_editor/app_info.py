"""
应用元信息（版本 / 项目 / 链接 / 声明）。

WebUI 与 GUI 共享同一份项目信息。
"""

VERSION = "v1.4.7-secondary"
PROJECT = "QDjob 二次开发版"

GITHUB_URL = "https://github.com/fujunchao/QDjob/tree/secondary-development"

DISCLAIMER = "本项目按 GPL-3.0 许可证开源协作维护。请遵守适用法律、上游服务条款和账号授权范围，并保护账号与运行数据。"
CAPTCHA_NOTICE = "图形验证码由本地验证码 sidecar（辅助容器）处理，点选识别可配置视觉识别接口。请自行确认该接口的使用条件与费用。"


def meta_dict():
    return {
        "version": VERSION,
        "project": PROJECT,
        "github": GITHUB_URL,
        "disclaimer": DISCLAIMER,
        "captcha_notice": CAPTCHA_NOTICE,
    }

