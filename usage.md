# 二开分支使用入口

`secondary-development` 分支主要面向 Linux 与 Docker Compose。请根据部署目标选择对应指南。

- 按[真实执行器指南](docs/REAL_EXECUTION.md)准备运行目录、构建或拉取镜像、设置调度，以及执行备份与回滚。
- 按[真实执行器管理端指南](docs/REAL_ADMIN.md)独立部署状态查看和验证码识别设置页面。
- 按[模拟执行与隔离演练指南](EXECUTION.md)使用虚构数据测试任务编排和执行控制。
- 按[统一报告服务指南](OBSERVER.md)部署报告网页、采集器及状态展示。
- 在 [WebUI 使用说明](WEBUI.md)中查看通用网页界面与配置方式。
- 在[问题排查](error_resolution.md)中检查容器、日志和常见配置错误。

本分支通过 Docker Compose 部署。镜像是否已发布可在 [GitHub Releases](https://github.com/fujunchao/QDjob/releases) 查询，构建步骤见 [Docker 镜像工作流](.github/workflows/docker-images.yml)，生产更新与回滚方式见[真实执行器指南](docs/REAL_EXECUTION.md)。运行所需的账号配置、Cookies、验证码识别 API Key（接口密钥）、TLS 证书和日志应保存在自己的运行环境中，避免提交到 GitHub 或公开分享。

欢迎通过 Pull Request（合并请求）提交代码或文档改进。提交的复现材料请先脱敏。
