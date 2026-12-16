# QDjob 二次开发版

<p align="right"><a href="README_zh.md">简体中文详细说明</a> · <a href="README.en.md">English</a></p>

QDjob 是面向起点阅读日常任务的自动化工具。本分支补充了 Linux Docker Compose 下的真实执行器、独立管理端、验证码 sidecar、运行状态报告和离线发行流程。

## 部署入口

- [真实执行器与生产运行说明](docs/REAL_EXECUTION.md)
- [真实执行器管理端](docs/REAL_ADMIN.md)
- [模拟执行与隔离演练](EXECUTION.md)
- [部署和配置说明](docker_config.md)、[常见问题](error_resolution.md)
- [完整中文项目介绍](README_zh.md)

真实运行需要用户自行提供账号配置、Cookies 和验证码视觉识别服务配置。`config.json` 与 `cookies/*.json` 已加入忽略规则，不应提交到 Git。真实执行会访问上游服务，请先阅读回滚与安全说明，并在自己的隔离环境中验证。

## Docker 镜像

镜像构建工作流位于 [`.github/workflows/docker-images.yml`](.github/workflows/docker-images.yml)。发布标签触发构建并推送到 GitHub Container Registry（GHCR）。工作流与镜像标签说明见 [发布文档](RELEASE.md)。

## 声明

本项目按仓库中的 [GPL-3.0 许可证](LICENSE) 发布。项目仅供学习交流。请遵守适用法律、服务条款和上游要求。使用者应自行承担运行、账号安全和数据保护责任。
