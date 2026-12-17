# 仓库开发约定

- 本项目日常开发的工作分支是 `secondary-development`。代码、测试和文档修改默认都在该分支进行。
- `main` 不是本项目的工作分支。除非用户明确要求，不要在 `main` 上开发、提交或发布本项目改动。
- 二开版本从 `secondary-development` 发布，版本标签使用 `vX.Y.Z-secondary`。推送标签会按 `.github/workflows/docker-images.yml` 运行发布流程。
- 修改真实任务执行流程后，先运行相关单元测试，并检查真实执行器镜像构建所用的文件和版本信息。
