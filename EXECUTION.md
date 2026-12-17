# 在 Linux 服务器上部署模拟执行服务

[执行服务](QDjob_editor/execution_service.py)支持[统一部署](OBSERVER.md)和[单独运行](compose.execution.yml)。执行镜像只依赖 Python 标准库及本项目源码。`--simulate` 仅启动[虚构任务](QDjob_editor/runtime/simulator.py)，每批约 8 秒。服务与现网原调度相互独立，启动和重启后均为 `paused`（暂停）。

现网使用统一部署。下文的单独部署只用于独立测试目录。统一项目中 `QDJOB_STATUS_DIR=/status` 指向专用快照目录，网页只读挂载该目录。独立运行默认不发布快照。状态文件写入失败后服务会重试，不接收来自快照的请求。

**本指南仅用于隔离演练。** 容器看到的 `/plan` 是模拟计划，状态里的 `legacy_enabled` 也只反映该目录。生产任务仍由原版负责。正式交接前另按[交接指南](HANDOVER.md)核对计划、历史记录和在途任务。

候选的**二开真实执行器**（二开源码镜像、独立 Compose、本地验证码 sidecar、真实模式备份与隔离验收）另见 [docs/REAL_EXECUTION.md](docs/REAL_EXECUTION.md)。它不改变本页模拟部署。真实执行器已在 Linux Docker 环境完成切换，修复了游戏中心动作链接兼容问题；2026-12-17 08:23 修复后的完整正常定时批次经执行服务与报告链路验证为 outcome=complete（8 完成、0 失败）。真实生产地址、账号、镜像标签和运行记录已从公开文档中省略。

## 首次启动

在有 Docker 权限的普通用户下，从仓库根目录运行。以下命令使用全新的 `execution-data`，如目录已存在会停止初始化。工作目录应位于支持文件锁的本地磁盘。不要挂载原版工作目录、登录数据、报告库或 Docker 管理套接字。

```bash
(
    set -eu
    umask 077
    test "$(id -u)" -ne 0
    test ! -e .env.execution
    mkdir execution-data
    mkdir execution-data/mock-plan execution-data/state
    printf '%s\n' '23 8 * * *' > execution-data/mock-plan/crontab.txt
    printf 'EXECUTION_UID=%s\nEXECUTION_GID=%s\n' "$(id -u)" "$(id -g)" > .env.execution
)
```

确认初始化成功后，在同一终端定义以下两个函数。后续更新、重启和撤回也用相同的配置文件。只具备 `sudo` 权限时，将函数中的 `docker compose` 改为 `sudo docker compose`。

```bash
execution_compose() {
    docker compose --env-file .env.execution -f compose.execution.yml "$@"
}
execution_control() {
    execution_compose exec -T executor python execution_service.py "$1" --workdir /state
}
execution_compose config --quiet
execution_compose build executor
execution_compose up -d --no-build --pull never --wait
execution_compose ps
execution_control status
```

首次启动预期为 `healthy`（服务存活）、`simulation`（模拟）、`paused`（暂停）、`idle`（无批次）。`health` 检查实例锁及 30 秒内的主循环心跳，不占用控制请求，也不代表调度已激活或上次执行成功。

| 配置 | 默认行为 |
| --- | --- |
| `EXECUTION_UID`、`EXECUTION_GID` | 容器用户和组均为 1000。应有权读取模拟计划并写入状态目录。 |
| `EXECUTION_DATA` | 默认 `./execution-data`。其下 `mock-plan` 只读挂载到 `/plan`，`state` 可写挂载到 `/state`。缺少目录时拒绝启动。 |
| `EXECUTION_CRON` | 默认 `23 8 * * *`，按上海时区每天 08:23。计划应和 `mock-plan/crontab.txt` 一致。演练不同计划请使用新目录，旧库绑定了原计划。 |
| 容器隔离 | 禁用网络，无公开端口，根文件系统只读，丢弃全部额外权限。仅能在服务器本机通过容器命令操作。 |

## 复现跨分钟验收

先构建镜像，再执行[验收脚本](deploy/check-execution.sh)。脚本用随机项目名和临时目录运行另一个容器，按真实时钟每分钟触发。首次触发后正常停服，重启核对退出码和暂停状态，修改模拟计划检查自动暂停。第二次触发时强制停止临时容器，重启确认显示未知、拒绝激活和手动提交。正常结束后自动撤回临时项目。整个过程约 1 至 3 分钟。

```bash
bash deploy/check-execution.sh
```

已配置非交互式 `sudo` 的服务器可使用 `bash deploy/check-execution.sh --sudo-docker`。强制中断仅发生在脚本新建的模拟容器内。

## 手动演练与异常处理

下例仅适用于上述默认模拟目录。创建的文件代表**模拟计划**已停用。`activate` 只允许本轮实例取得提交权，交接当分钟内手动与定时均被拦截。

```bash
touch execution-data/mock-plan/.qdjob_schedule_disabled
execution_control activate
execution_control status
# 到下一分钟后再提交一次，避开模拟计划分钟。
execution_control manual
execution_control status
execution_control pause
execution_control status
```

- `manual` 返回启动回执。用 `status` 核对同一批次的 `execution.id`、`state` 和 `exit_code`。`running` 表示在途，`closed` 表示已结束。模拟任务正常退出时可用[独立报告](REPORTS.md)观察到 2 项启动、1 项完成、1 项需人工处理。
- `pause` 撤销提交权，保留在途任务。`safe_to_resume` 只核对当前执行库、时间和模拟标记，不授权切换现网。演练完成且没有在途任务后，可用 `unlink execution-data/mock-plan/.qdjob_schedule_disabled` 恢复样本初始状态。
- `busy` 表示已有任务或未确认记录，`duplicate` 表示同一分钟已经执行过，`transition_minute` 表示尚在交接分钟。定时只检查当前分钟，错过的任务不会补跑。计划改变、不可读或模拟原调度重新启用时会暂停。
- `occupied` 表示另一控制请求仍占用通道。每个请求最多等候约 15 秒。服务启动时丢弃遗留请求，跨重启的延迟提交返回 `restarted`。发生超时或 `unknown` 时先查状态，不自动重发。监督中断后，即使 `running=false` 也无法据此确定任务已结束。保留数据库、标记和日志，人工核实后再决定如何处理。
- 控制命令退出码 `0` 表示操作受理或查询成功，`2` 表示拒绝、需要核对或参数错误，`1` 表示运行环境异常。`offline` 和 `stale` 分别表示服务未就绪和心跳过期。

## 更新、停服与撤回

`execution_control pause` 后确认 `execution.running=false` 且结果已知。`execution_compose stop executor` 会通知服务停止提交并等待在途任务，当前模拟环境最多等待 2 分钟。直接发出 `execution_control stop` 只表示主循环收到停服请求，容器可能因 `unless-stopped` 策略再次启动。需要保持停服时用 Compose 的 `stop` 或 `down`。

```bash
execution_control pause
execution_control status
execution_compose stop executor
execution_compose ps -a
# 更新时重新构建并启动，确认服务仍暂停。
execution_compose build executor
execution_compose up -d --no-build --pull never --wait
execution_control status
# 仅在需要撤回模拟项目时执行。
execution_compose down
```

撤回后保留绑定目录。备份时应在停服后整体保存 `state` 和 `mock-plan`。`state/.qdjob-execution.sqlite3` 记录批次和交接，`.qdjob-control.sqlite3` 传递操作和回执，`logs/manual_run.log` 记录模拟输出。不要用清空数据库或删除运行标记来解除未知状态。
