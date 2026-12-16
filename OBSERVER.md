# 统一部署报告与模拟执行服务

在 Linux 上使用 [compose.observer.yml](compose.observer.yml) 管理 `qdjob-observer` 项目。原版发行容器继续负责真实任务和定时。网页沿用独立报告口令，默认端口 `33990`。报告采集器与模拟执行器断网运行，网页没有任务提交接口。

| 服务 | 读取 | 写入 | 如何判断可用 |
| --- | --- | --- | --- |
| `collector` 采集器 | 原版日志目录 `/input` | `/history` 中的脱敏摘要库 | 最近一次采集心跳在 120 秒内，另核对网页上的采集警告 |
| `web` 网页 | 只读 `/history` 和 `/status` | `/state` 中的独立登录设置 | `/api/health` 返回只读状态，登录后可查历史 |
| `executor` 模拟执行器 | 只读模拟计划 `/plan` | 自己的 `/state` 和单向快照 `/status` | 实例锁和 30 秒内的心跳有效，重启后调度暂停 |

`/state` 在两个容器中对应不同的宿主目录。网页不挂载原版工作目录、原始日志、模拟执行库或控制库。三个容器都没有 Docker 管理套接字。网页使用[报告镜像](Dockerfile.reports)，执行器使用[执行镜像](Dockerfile.execution)。原有两份单独部署配置仍可独立用于演练，同一数据目录只运行一套服务。

## 配置和构建

以下示例从源码根目录运行，使用有 Docker 权限的普通用户、Docker Compose 和 Python 3.11 以上版本。将发布目录与数据目录分开。先创建归该用户所有的部署根目录，确认可只读访问原版日志。

```bash
umask 077
base=/srv/qdjob-observer
mkdir -p "$base/backups"
test ! -e "$base/.env.observer" && cp .env.observer.example "$base/.env.observer"
```

按实际情况修改 [环境文件示例](.env.observer.example) 中的变量。不要在其中保存登录口令。环境变量可覆盖文件设置，启动前用 `observer_compose config` 核对最终挂载路径、地址和镜像。

| 变量 | 用途 |
| --- | --- |
| `OBSERVER_DATA` | 数据根目录的绝对路径。默认示例为 `/srv/qdjob-observer/data`。下分 `report-data`、`execution-data` 和 `status`。 |
| `OBSERVER_UID`、`OBSERVER_GID` | 运行用户与组的数字编号，用 `id -u` 和 `id -g` 查询。三个容器共用普通用户以读取权限为 `0600` 的状态文件。 |
| `REPORT_LOG_DIR` | 只填写原版日志目录的绝对路径。模拟执行器的日志留在独立目录。 |
| `REPORT_BIND`、`REPORT_PORT` | 默认 `127.0.0.1`、`33990`。如需开放给局域网，使用宿主机的指定局域网地址。 |
| `REPORT_NETWORKS` | 直接连接来源的允许网段，逗号分隔。留空时不做应用层来源限制。发布至局域网时可填 `127.0.0.1/32,192.0.2.0/24（文档示例网段，部署前请替换）`，按现场调整并保留容器内健康检查地址。 |
| `REPORT_IMAGE`、`EXECUTION_IMAGE` | 当前镜像标签分别为 `qdjob-reports:0.2.0`、`qdjob-execution:0.2.0`。升级时使用新标签，保留前一版本及其镜像标识以便切回。 |
| `EXECUTION_CRON` | 模拟计划，示例为每天 08:23。与 `mock-plan/crontab.txt` 保持一致。生产计划仍在原版中管理。 |

应用层网段检查对所有网页路由生效，仅依据直连来源。代理或宿主机端口转发可能改变网页看到的来源。应同时限制宿主入口，从允许的客户端实测访问。HTTP 无传输加密，跨不可信网络时另行配置加密访问。

```bash
observer_compose() {
    docker compose --env-file "$base/.env.observer" -f compose.observer.yml "$@"
}
observer_compose config --quiet
observer_compose build collector executor
bash deploy/check-observer.sh
```

仅通过非交互 `sudo` 使用 Docker 时，将函数中的 `docker compose` 改为 `sudo -n docker compose`，验收脚本加 `--sudo-docker`。脚本默认使用上述镜像标签，若使用自定义镜像可显式导出这两个镜像变量。它创建独立项目、临时目录、随机本机端口、虚构日志和一次性口令，验证登录、停用模拟执行器期间的历史查询，以及从备份恢复后重新启动。退出时撤回临时项目。

## 首次启动或迁移

**新装**时在空目录创建数据。已有报告服务时跳过这组新装命令，按后面的迁移步骤操作。示例沿用默认数据路径和模拟计划。

```bash
(
    set -eu
    umask 077
    mkdir "$base/data"
    mkdir -p "$base/data"/{report-data/{state,history},execution-data/{state,mock-plan},status}
    printf '%s\n' '23 8 * * *' > "$base/data/execution-data/mock-plan/crontab.txt"
    observer_compose run --rm --no-deps --pull never web python webui.py --init-password --workdir /state
    observer_compose up -d --no-build --pull never --wait --wait-timeout 60
)
```

**从原报告系统服务和独立模拟容器迁移**时，先确认报告端使用落盘的独立口令和会话密钥，模拟执行器已暂停且无在途或结果未知的批次。明确旧服务的目录、启动命令和回退路径。以下 `old_reports` 应有 `history`、`state`，`old_execution` 应有 `mock-plan`、`state`。按实际路径替换。备份仅保存在受限目录。

```bash
old_reports=/srv/qdjob-reports
old_execution=/srv/qdjob-execution/execution-data
snapshot="$base/backups/$(date +%Y%m%d-%H%M%S)"
python3 deploy/observer_data.py backup --reports "$old_reports" --execution "$old_execution" --output "$snapshot"
python3 deploy/observer_data.py verify "$snapshot"
python3 deploy/observer_data.py restore "$snapshot" --output "$base/preview-data"
```

1. 先演练恢复。复制环境文件，将 `OBSERVER_DATA` 改为上述预览目录的绝对路径，`REPORT_BIND` 改为 `127.0.0.1`，`REPORT_PORT` 改为未占用端口。用 `docker compose -p qdjob-observer-preview --env-file 预览环境文件 -f compose.observer.yml` 管理预览。检查新旧项目没有共用可写挂载。验证重启、批次数、最近结果和登录设置后，用同一项目参数执行 `down`。
2. 正式迁移前停止旧模拟容器和旧采集器，保留旧网页供查询。此时使用新备份目录重新执行 `backup` 和 `verify`，将这份备份 `restore` 到尚不存在的正式数据目录。保留旧目录原件。**不要重新初始化口令。**
3. 用正式环境的 `observer_compose up -d --no-build --pull never --wait collector executor`。核对采集心跳、数据库、状态快照和[日志重建结果](HANDOVER.md)。原调度启用或旧记录缺少结束证据会产生待核对项，需要分别核实。
4. 停止旧报告网页，执行 `observer_compose up -d --no-build --pull never --wait web`。检查通过后再取消旧报告系统服务的开机启动，保留旧服务文件和旧镜像。下次重启仍由新容器提供报告。

## 日常核对和恢复

```bash
observer_compose ps
observer_compose exec -T executor python execution_service.py status --workdir /state
observer_compose exec -T web python -c 'from runtime.execution_status import read_status; print(read_status("/status"))'
```

从允许访问的客户端打开 `/run`。未登录时跳转登录页，`/api/runs` 和 `/api/execution-status` 返回 401。登录后核对最近手动和定时记录、筛选汇总和候选服务状态。网页状态条每 10 秒更新，模拟执行器约每 2 秒发布一次快照。手动刷新也会更新历史。正常停服会撤回快照，异常中断可能保留最后一次结果，满 30 秒后查询会显示心跳过期。损坏或无法读取时隐藏旧批次结果。状态条和报告库分别读取，快照故障不影响历史查询。

[备份工具](deploy/observer_data.py)通过 SQLite 备份接口保存报告库和模拟执行库，连同独立登录设置、模拟计划、可选停用标记和模拟日志生成文件指纹及批次数清单。控制请求、进程锁、心跳、原版登录目录和原始生产日志不在备份中。环境文件、发布源码和镜像另行保留。校验用于发现文件损坏，备份仍须可信并限制读取。

日常备份时先暂停模拟执行器，核对状态，再按需停服以获得静止副本。将上方备份命令的源目录换成 `$base/data/report-data` 和 `$base/data/execution-data`。恢复命令只接受新目录。遇到校验错误保留原件，将失败目录隔离，核对原因后换新目录重试。恢复后先用预览项目核对，停旧项目后再更改 `OBSERVER_DATA`、重启和验证。勿将旧快照覆盖到正在运行的数据库上。

**撤回本次迁移**时先核对有无新批次，保留迁移后新增的摘要和模拟记录。确认模拟服务暂停且无在途任务后执行 `observer_compose down`，再用原服务文件 `sudo systemctl enable --now qdjob-report-collector.service qdjob-report-web.service` 恢复旧报告，按[单独部署指南](EXECUTION.md)从旧目录启动原模拟容器。确认 33990 可登录、历史重放一致和模拟调度暂停。原始日志已轮转的历史需用保留的报告库恢复。全程不变更原版定时计划。
