# 管理端、模拟执行与只读报告

使用 Linux amd64 离线包时，请按[发行指南](RELEASE.md)核验、构建并备份，环境文件放在解包目录之外。下面保留了从源码独立部署的操作，包括普通联网和自备离线安装包两种构建方式。

本指南用于 **QDjob 的隔离模拟栈**，不是生产部署手册。入口为 [统一 Compose 配置](compose.orchestration.yml)，由独立管理网页、模拟执行器、只读采集器及只读报告网页组成。该项目不会调用真实账号或网络业务接口；执行命令固定为 `--simulate-profiles`。它不能替代现有发行版的任务执行，也没有接管生产定时。

## 数据流与安全边界

1. 管理网页把最多 3 个档案转换成固定任务开关清单，原子写入独立的 `switches/tasks.json`。名称、备注和登录凭据不进入执行输入。
2. 执行器以只读方式挂载开关目录，每批开始时读取并校验一次快照。监督进程统一分配批次号、互斥和退出码；服务启动或重建后默认暂停。
3. 采集器仅读取本演练执行器的 `state/logs`，把固定字段摘要写入独立报告库；报告网页以只读方式查看摘要和状态快照。
4. Compose 将管理数据、执行状态、计划、交换快照、报告库和报告登录状态放在相互独立的绑定目录。容器使用非特权 UID/GID、只读根文件系统并丢弃额外 Linux 权限。

`deploy/check-orchestration.sh` 会在临时项目上再覆盖为完全断网，并取消网页端口发布；它通过容器内命令直接调用测试接口。因此，**测试脚本的断网结果只证明该验收项目**。日常 Compose 为网页发布端口保留 Docker 网络，不能据此声称管理网页或报告网页没有出站网络。项目所有数据目录都须使用新的演练路径，绝不能指向原版配置、账号目录或现有生产报告库。

## Linux 上准备独立目录

建议在服务器源码目录中操作，并让运行 Docker 的普通用户拥有所有绑定目录。不要覆盖已有 `.env.orchestration`；首次设置从模板复制后编辑绝对路径、专用镜像名前缀以及与该用户匹配的 UID/GID。

```bash
umask 077
cp -n .env.orchestration.example .env.orchestration
id -u
id -g
```

编辑 `.env.orchestration` 中的 `ORCHESTRATION_DATA`、`ORCHESTRATION_UID`、`ORCHESTRATION_GID`，并新增唯一的 `ORCHESTRATION_PREFIX=qdjob-8d-simulation`。让 Compose 项目名 `qdjob-8d-simulation` 与镜像前缀保持一致；再次演练时使用另一个全新的名字和数据目录。模板默认数据目录为 `/srv/qdjob-orchestration/data`，网页仅发布在本机 `127.0.0.1` 的 33993 和 33994 端口。

```bash
. ./.env.orchestration
sudo install -d -m 700 -o "$ORCHESTRATION_UID" -g "$ORCHESTRATION_GID" \
  "$ORCHESTRATION_DATA/manager" "$ORCHESTRATION_DATA/switches" \
  "$ORCHESTRATION_DATA/status" "$EXECUTION_DATA/mock-plan" \
  "$EXECUTION_DATA/state/logs" "$REPORT_DATA/history" "$REPORT_DATA/state"
printf '%s\n' "$EXECUTION_CRON" > "$EXECUTION_DATA/mock-plan/crontab.txt"
```

若从容器 registry 拉取 Python 基础镜像的网络不可用，应先在联网环境取得 `python:3.13-slim` 并传到服务器。离线构建还需在 Linux/Python 3.13 兼容环境中准备管理端与报告端的 wheel：

```bash
mkdir -m 700 -p wheels
docker run --rm --user "$(id -u):$(id -g)" \
  -v "$PWD:/work" -w /work python:3.13-slim \
  python -m pip download --only-binary=:all: --dest wheels \
    -r requirements-manage.txt -r requirements-reports.txt
```

设置 `.env.orchestration` 的 `MANAGE_PACKAGES=offline` 和 `REPORT_PACKAGES=offline`。源码方式默认使用 `python:3.13-slim` 标签。[发行构建脚本](deploy/build-release.sh)使用锁定的镜像配置 ID 和带 SHA-256 的依赖清单。私有环境文件和数据目录始终单独保管。

## 构建及首次启动

用唯一项目名和唯一镜像前缀，避免与既有项目或生产服务冲突：

```bash
orchestration_compose() {
  docker compose --env-file .env.orchestration \
    -p qdjob-8d-simulation -f compose.orchestration.yml "$@"
}

orchestration_compose config --quiet
orchestration_compose build --pull=false manager executor collector
```

第一次启动前，为管理端和报告网页分别设置不少于 12 位的不同口令；命令会保存哈希到各自独立的 `/state`，不会覆盖已有口令文件：

```bash
orchestration_compose run --pull never --rm --no-deps manager \
  python webui.py --mode manage --workdir /state --init-password
orchestration_compose run --pull never --rm --no-deps web \
  python webui.py --mode reports --workdir /state --init-password
```

模拟计划目录是专用的候选计划。写入停用标记后，执行服务才允许显式激活该模拟计划：

```bash
touch "$EXECUTION_DATA/mock-plan/.qdjob_schedule_disabled"
orchestration_compose up -d --no-build --pull never --wait --wait-timeout 60
orchestration_compose ps
orchestration_compose exec -T executor \
  python execution_service.py status --workdir /state
```

首次状态应为 `paused`，模式应为模拟。若计划、开关快照或状态有问题，保持暂停并先检查，不要清空执行数据库、标记或日志来解除未知状态。容器中的管理网页入口为 `http://127.0.0.1:33993/`，报告网页入口为 `http://127.0.0.1:33994/run`；远程访问可通过受信任的 SSH 隧道或反向代理，并且不要直接把端口公开到互联网。

## 手动控制与完整验收

以下命令仅适用于新建的模拟目录。计划须与 `EXECUTION_CRON` 完全一致；服务重启或容器重建后都应重新确认其保持暂停。

```bash
orchestration_compose exec -T executor \
  python execution_service.py activate --workdir /state
orchestration_compose exec -T executor \
  python execution_service.py status --workdir /state
# 仅在不与计划分钟冲突时提交；重复批次和同分钟触发会被拒绝。
orchestration_compose exec -T executor \
  python execution_service.py manual --workdir /state
orchestration_compose exec -T executor \
  python execution_service.py pause --workdir /state
```

`activate` 开放此轮模拟提交权；手动和定时触发共用同一监督器。请选取确认没有在途批次的独立演练时段，并在结束后 `pause`。批次编号、任务终态、跳过项和退出码应同时出现在执行状态与只读报告中；不确定结果时不要重复提交。

使用普通用户运行 `bash deploy/check-orchestration.sh`。需要提权时追加 `--sudo-docker`，要求 `sudo -n docker` 可用。推荐从核验过的离线包执行。直接在源码目录运行时，需要预先准备 `wheels/`，并确保本地 `python:3.13-slim` 对应[锁定的镜像 ID](deploy/python-image.json)。[验收脚本](deploy/check-orchestration.sh)用随机项目名和临时目录执行两批模拟任务，核对任务互斥、批次报告、重建暂停及备份恢复。退出时只清理本次项目。

**2026-12-14 验收记录：**Linux 断网容器全套自动化测试 140 项通过；端到端验收构建管理、执行、报告镜像成功，模拟定时批次完成 16 项并跳过 2 项，手动批次完成 17 项并跳过 1 项。两批均以退出码 0 结束，报告中的批次编号与执行器一致。暂停并重建容器后状态仍为暂停、历史无重复批次。脚本退出码为 0，临时容器和镜像已撤回。以上 Linux Docker 结果是本项目的交付验收依据。

## 停止、备份与当前限制

```bash
orchestration_compose exec -T executor \
  python execution_service.py pause --workdir /state
orchestration_compose ps
orchestration_compose down
```

`down` 保留宿主绑定目录。先核对执行器已暂停、没有在途或未知批次并确认报告已采集，停服后按[发行指南](RELEASE.md)运行 `backup-stack`。开关快照和心跳会在恢复后重新生成。不要使用 `down -v`、全局清理命令或清理其他项目的镜像。

当前发行范围仅限隔离模拟。真实账号登录、真实业务执行、短信交付和生产调度切换均未纳入该栈。
