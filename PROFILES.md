# 独立版本表和本地档案

[命令行工具](QDjob_editor/manage_profiles.py)维护软件版本、档案名称、备注以及它们的关联。使用独立的 [Compose 项目](compose.profiles.yml)，每条命令启动一个断网容器，完成后退出。它只挂载自己的数据目录，不需要登录、任务执行器或报告网页。名称和备注是普通文本，命令参数可能进入终端历史，只填写不敏感的内容。

## 用 Linux Docker 试用

在源码根目录、使用有 Docker 权限的普通用户运行。以下用一次性的新目录演示。再次使用时将 `PROFILES_DATA` 设为同一目录的绝对路径。若机器已缓存 `python:3.13-slim`，构建无需安装其他依赖。

```bash
umask 077
export PROFILES_UID="$(id -u)" PROFILES_GID="$(id -g)"
export PROFILES_DATA="$PWD/profiles-data"
mkdir -m 700 "$PROFILES_DATA"
docker compose -f compose.profiles.yml build profiles
qdjob_profiles() {
    docker compose -f compose.profiles.yml run --rm --no-deps --pull never -T profiles "$@"
}
qdjob_profiles versions
qdjob_profiles save-profile 演练 --version 7.9.420 1656 --note 初次登记
qdjob_profiles save-profile 演练 --note 已复核
qdjob_profiles profiles
```

第一次查到 6 条[内置记录](QDjob_editor/versions.json)。两次保存只生成一条「演练」，备注改为「已复核」，版本关联仍为 `7.9.420` 和 `1656`。列表输出 JSON（结构化文本），保存或删除成功返回 `{"ok": true}`。如有自定义镜像标签，构建和运行时使用相同的 `PROFILES_IMAGE`。

## 版本覆盖与删除

[存储模块](QDjob_editor/core/profiles.py)以版本号、版本编号的组合定位记录。`sdkversion` 是本项目记录的 SDK（软件开发工具包）版本字段。下面的 `402`、`7.9.999`、`9001` 和 `450` 仅为演练数据，不代表已验证的客户端版本。

```bash
qdjob_profiles save-version 7.9.420 1656 402
qdjob_profiles save-version 7.9.999 9001 450
qdjob_profiles versions
qdjob_profiles delete-version 7.9.420 1656
qdjob_profiles save-profile 演练 --version 7.9.999 9001
qdjob_profiles save-profile 演练 --clear-version
qdjob_profiles delete-version 7.9.999 9001
qdjob_profiles delete-profile 演练
```

- `source` 表示来源。`builtin` 是内置版本，`override` 是同一组合的覆盖值，`local` 是本地新增。覆盖保持顺序，新增排到末尾。删除覆盖后恢复内置值，不能删除内置表本身。
- 关联只保存组合键。删除关联中的纯本地版本会被拒绝，先换版本或显式解除关联。更新档案时省略备注或版本会保留旧值。`--note ''` 清空备注。名称首尾去空格，长度为 1 至 40 个可打印字符，备注最长 500 字。
- 命令未能完成读写或校验失败时退出码为 `1`。参数用法错误时退出码为 `2`。查询不建文件。只读报告没有新增写入路由，也不挂载这里的文件。

## 数据维护

`versions.json` 只存本地新增与覆盖，`profiles.json` 只管理普通档案。旧版设备文件、账号文件和任务配置不参与导入或写回。不要把原版、源码、报告或执行服务的数据目录设为档案目录。内置表随镜像发布，本地版本表和档案文件的 Linux 权限为 `0600`，仅所属用户可读写。

两个文件共用 `.profiles.lock`，写入中再次编辑会被拒绝。操作系统在进程退出后释放锁，锁文件可保留。每次变更通过同目录临时文件原子替换一个文件，保留其他记录和扩展字段。遇到 JSON 损坏、重复键或重复记录会报错并保留原文件。此时先复制原文件，再核对并修复副本。工具不会自动清空或按空表重建损坏文件。

备份时等命令全部退出，复制整个独立数据目录并记录镜像标签。恢复到新目录后，设置 `PROFILES_DATA` 并先执行 `versions`、`profiles` 核对，再编辑。该目录单独备份，[统一部署备份](OBSERVER.md)只包含报告和模拟执行数据。回滚时切回原镜像与相应目录即可，不涉及生产定时计划。

[离线回归](tests/test_profiles.py)覆盖换目录、更新重读、未知字段保留、关联约束、写入中断、损坏文件、并发写锁和命令行多次启动。Linux 另检查符号链接隔离。
