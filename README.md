# QDjob 二次开发版

<p align="right"><a href="README_zh.md">简体中文详细说明</a> · <a href="README.en.md">English</a></p>

QDjob 是面向起点阅读日常任务的自动化工具。本分支主要面向 Linux 服务器与 Docker Compose，提供真实执行器、独立管理端、验证码 sidecar（辅助容器）、运行报告和隔离模拟工具。

当前文档对应 [`secondary-development` 二开分支](https://github.com/fujunchao/QDjob/tree/secondary-development)。部署时请使用该分支的源码，或二开版本标签对应的镜像与 Compose 文件。

## 部署入口

- [真实执行器与生产运行说明](docs/REAL_EXECUTION.md)
- [真实执行器管理端](docs/REAL_ADMIN.md)
- [模拟执行与隔离演练](EXECUTION.md)
- [部署和配置说明](docker_config.md)、[常见问题](error_resolution.md)
- [中文功能、部署和安全说明](README_zh.md)

真实运行需要用户自行提供账号配置、Cookies 和验证码视觉识别服务配置。`config.json` 与 `cookies/*.json` 已加入忽略规则，不应提交到 Git。真实执行会访问上游服务，请先阅读回滚与安全说明，并在自己的隔离环境中验证。

## Docker 镜像

镜像构建工作流位于 [`.github/workflows/docker-images.yml`](.github/workflows/docker-images.yml)。向二开分支推送会执行测试与构建检查，发布版本标签会触发镜像构建并推送到 GitHub Container Registry（GHCR）。已发布版本见 [GitHub Releases](https://github.com/fujunchao/QDjob/releases)。

## 贡献与许可

本项目按 [GPL-3.0](LICENSE) 许可证开源，欢迎通过 Pull Request（合并请求）改进代码和文档。公开分享复现材料或日志片段前，请移除 Cookies、API Key（接口密钥）、账号标识和内网地址。

请遵守适用法律、上游服务条款和账号授权范围，并妥善保护运行数据。项目基于上游 QDjob 开发，保留仓库中的许可与来源说明。
