# QDjob 二次开发版

<p align="right"><a href="README.md">简体中文概览</a> · <a href="README.en.md">English</a></p>

这是 QDjob 的社区二次开发分支，主要面向 **Linux 服务器与 Docker Compose**。仓库公开当前分支的实现源码、容器定义和测试。真实执行、模拟执行、管理页面和报告服务按独立容器部署。

## 功能

- **真实执行器**从本仓库的 QDjob 源码运行定时或手动触发的任务。账号配置和 Cookies 由部署者自行准备。
- **验证码 sidecar（辅助容器）**在本地处理 TDC、PoW 和滑块计算。点选识别可接入兼容的视觉识别服务，需自行配置接口地址、模型和密钥。
- **真实执行器管理端**用于查看状态与配置摘要，并设置验证码识别参数。此页面不提供账号编辑、任务触发或调度控制。
- **运行报告与模拟演练**通过独立服务查看任务摘要，模拟任务使用虚构输入，与真实执行器隔离。
- **档案管理**用于独立维护软件版本和普通档案数据。

## 部署

按用途阅读对应的 Compose 指南，生产执行器与管理端应分别部署并保留回滚方案。

- [真实执行器部署、控制与回滚](docs/REAL_EXECUTION.md)
- [真实执行器管理端](docs/REAL_ADMIN.md)
- [隔离模拟与任务编排](EXECUTION.md)、[统一报告服务](OBSERVER.md)
- [档案管理](PROFILES.md)、[管理端部署](MANAGE.md)
- [Docker 配置说明](docker_config.md)、[问题排查](error_resolution.md)

容器镜像由 GitHub Actions 构建。请从 [GitHub Releases](https://github.com/fujunchao/QDjob/releases) 选择二开分支发布的版本。源码和工作流见 [`secondary-development` 分支](https://github.com/fujunchao/QDjob/tree/secondary-development)，浏览和部署时请保持在该分支或对应的版本标签。

## 配置与安全

- `config.example.json` 是空白配置模板。真实配置请在服务器本地创建。`config.json`、`cookies/*.json`、API Key、证书和运行日志都属于敏感数据，不要提交到仓库或公开分享。
- TDC 沙箱需要支持 Landlock 和 seccomp 的 Linux 内核。部署前请阅读 [sidecar 安全边界](captcha_sidecar/README.md)。
- 执行器会访问上游服务，接口和风控行为可能变化。遇到未知状态时应暂停并核实，避免重复执行有副作用的任务。
- 上游登录辅助源码和任务签名源码在本分支可见。部分能力仍有限制，例如不能仅凭设备资料完整生成 Sora/ibex 指纹；这属于尚未实现或验证完成的功能边界。

## 贡献与许可

本项目依据仓库中的 [GPL-3.0 许可证](LICENSE) 开源，欢迎通过 Pull Request（合并请求）提交代码和文档改进。分享复现材料前，请删除账号标识、Cookies、API Key（接口密钥）、验证码内容和内网地址。

请遵守适用法律、上游服务条款和账号授权范围，并妥善保护运行数据。项目基于上游 QDjob 开发，保留仓库中的许可与来源说明。
