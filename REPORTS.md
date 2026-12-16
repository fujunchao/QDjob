# QDjob 独立运行报告

原发行版继续运行任务和定时计划。报告端以独立口令登录，只展示脱敏统计、任务类别和通知预览。无须安装 QDjob 核心、导入用户配置或访问起点。源码默认进入 `reports`（报告模式）。原版编辑器的说明见 [WEBUI.md](WEBUI.md)。

现网采用[统一部署](OBSERVER.md)，包含采集器、网页和单独的模拟执行器。本文保留报告端独立运行的说明。已有统一项目时不要在同一目录再启动采集器。

## 先看哪些任务需要处理

1. 打开报告端的 `/run` 并登录。点选一个批次，查看完成数、已启动数、退出码和各项结果。用户编号仅在本批内有效。
2. 在「任务问题」选择「需人工处理」「执行失败」或「主动停止」。即使某批没有退出码，已记录的问题仍可筛出。「批次结果」筛选针对整个批次。多个条件取交集。
3. 上方汇总覆盖筛选结果的**所有页、所有匹配批次内的全部任务**。例如，选择需人工处理后，完成数仍包含这些批次中已经完成的任务。点「清除筛选」恢复完整列表。
4. 展开「通知预览」查看脱敏内容。当前没有接入真实推送。处理账号问题请使用原有入口，报告页没有任务执行、原始日志、配置、更新和调度接口。
5. 统一部署时，顶部「候选执行器」单独显示模拟调度和最近模拟批次的进程状态。下方历史只统计采集到的原版批次。候选端暂停时，原版仍会按自己的计划运行。

「进程正常退出」表示退出码为 0。「完成」表示执行器明确记录任务完成，无法据此判断权益是否到账。跳过项不计入已启动数。结束证据缺失、任务结果不全或记录冲突时显示「信息不足」。

## 在 Linux 服务器上使用 Docker Compose

[报告服务配置](compose.reports.yml)将采集器和网页分开。两者共用[报告镜像](Dockerfile.reports)，均使用非特权用户和只读根文件系统。采集器只读挂载日志，禁用网络，独占摘要库写入权。网页只读挂载摘要库，登录状态保存在自己的目录。以下命令仅部署这两项服务。

首次部署时在仓库根目录执行下列命令。使用有 Docker 权限的普通用户，确认能读取指定日志。`REPORT_LOG_DIR` 只指向日志目录。若使用模拟日志，可改成已运行过模拟任务的 `"$PWD/execution-data/state/logs"`。`REPORT_BIND` 默认只监听服务器本机，默认端口为 `33990`。已有报告服务时请使用单独的项目名、数据目录和未使用的端口。

```bash
export REPORT_LOG_DIR=/srv/qdjob/logs
export REPORT_UID="$(id -u)"
export REPORT_GID="$(id -g)"
export REPORT_DATA="$PWD/report-data"
export REPORT_BIND=127.0.0.1
export REPORT_PORT=33990
mkdir -p "$REPORT_DATA/history" "$REPORT_DATA/state"
chmod 700 "$REPORT_DATA/history" "$REPORT_DATA/state"
docker compose -f compose.reports.yml config --quiet
docker compose -f compose.reports.yml build collector
# 仅首次运行时在容器内交互设置独立口令，已有口令文件不会被覆盖。
docker compose -f compose.reports.yml run --rm --no-deps --pull never web python webui.py --init-password --workdir /state
docker compose -f compose.reports.yml up -d --no-build --pull never --wait
docker compose -f compose.reports.yml ps
```

在同一环境下执行后续命令。若将变量保存到 `.env.reports`，每条命令均应使用 `docker compose --env-file .env.reports -f compose.reports.yml`。不要把登录口令写入环境文件。需要从局域网访问时，可将 `REPORT_BIND` 指向服务器的局域网地址，并限制访问来源。迁移前先备份原库和登录状态，避免两套采集器写入同一目录。

2026-12-13 在服务器的独立 Compose 项目上完成构建、初始化、采集、登录查询和重启验证。未登录查询返回 HTTP 401，登录后读到 1 批模拟任务，采集器和网页重启后仍为同一批。临时项目已撤回，随后正式报告服务迁至统一项目。

## 在本机运行

以下命令在仓库根目录执行。已测试 Python 3.11 和 3.13，SQLite 需要支持 `json_extract`。建议使用独立虚拟环境。若系统命令是 `python3`，请相应替换 `python`。

```bash
python -m pip install -r requirements-reports.txt
python QDjob_editor/webui.py --init-password --workdir ./report-data/state
python QDjob_editor/webui.py --mode reports --workdir ./report-data/state --log-dir ./input-logs --no-browser --no-tray
```

- 将 `./input-logs` 换成只读的上游日志目录或测试副本。省略 `--log-dir` 可查看空页面或已保存的报告。默认地址为 `http://127.0.0.1:33990/run`。选择「刷新」读取变化。
- `--init-password` 交互输入两次至少 12 位的独立口令，只写入哈希文件 `.webui_auth.json`，不覆盖已有文件，不启动网页。若继承了旧编辑器的 `QDJOB_WEBUI_PASSWORD`，先在当前终端清除。不要把口令放入命令行、代码库或 Compose 文件。
- 默认工作目录为 `~/.qdjob-reports`。指定 `--workdir` 时应选择独立目录，不能包含原配置或 `cookies`，也不能和输入日志目录重叠。保护工作目录中的口令哈希和 `.webui_secret_key` 会话密钥。
- 建议仅监听本机。若需局域网访问，在可信网络中限制访问来源，跨网络访问使用加密通道。直接使用 HTTP 时登录信息和页面内容没有传输加密。

## 分离采集与网页

在常驻环境将两个进程分开运行，使用同一个本地 SQLite 摘要库。完成上述口令初始化后，先启动采集器，等首次采集成功再启动网页。勿同时运行其他写入同一数据库的采集器。

```bash
python QDjob_editor/collect_reports.py --log-dir ./input-logs --database ./report-data/history/reports.sqlite3
```

```bash
python QDjob_editor/webui.py --mode reports --workdir ./report-data/state --report-db ./report-data/history/reports.sqlite3 --no-browser --no-tray
```

| 进程 | 只读 | 可写 | 运行方式 |
| --- | --- | --- | --- |
| 采集器 | 指定的日志目录 | `history` 摘要库目录 | 无须网络，只用 Python 标准库。每 30 秒检查一次，加 `--once` 只执行一轮。 |
| 网页 | `history` 摘要库目录 | `state` 登录状态目录 | 无须访问上游目录。采集心跳超过 120 秒未更新时，页面警告并显示已存数据。 |

`--report-db` 与 `--log-dir` 互斥。可用 `QDJOB_REPORT_DB` 和 `QDJOB_LOG_DIR` 分别设置。控制网页的其他环境变量为 `QDJOB_WORKDIR`、`QDJOB_HOST` 和 `QDJOB_PORT`。在 Linux 上以普通用户运行，使用文件权限或只读挂载隔离目录。不要挂载原程序工作目录或 Docker 管理套接字。

### 以 systemd 管理两项服务

[采集服务示例](deploy/systemd/qdjob-report-collector.service)和[网页服务示例](deploy/systemd/qdjob-report-web.service)使用普通系统用户 `qdjob-reports`。示例假设源码位于 `/srv/qdjob-reports/src/QDjob_editor`，虚拟环境位于 `/srv/qdjob-reports/venv`，日志目录位于 `/srv/qdjob/logs`。根据本机布局调整路径和用户。保留两个服务各自的访问范围。

在新主机上先准备用户、目录和依赖。用户需要能读取日志和源码，两个数据目录 `history`、`state` 归该用户所有，权限设为 `0700`。用该用户和虚拟环境中的 Python 执行 `--init-password --workdir /srv/qdjob-reports/state`。下列命令仅用于新装，已有部署请先核对服务文件。

```bash
sudo systemd-analyze verify deploy/systemd/qdjob-report-collector.service deploy/systemd/qdjob-report-web.service
sudo install -m 0644 deploy/systemd/qdjob-report-collector.service deploy/systemd/qdjob-report-web.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now qdjob-report-collector.service qdjob-report-web.service
systemctl is-active qdjob-report-collector.service qdjob-report-web.service
```

`GET /api/health` 检查网页是否存活，预期 `read_only=true`、`scheduler=false`。再登录页面检查是否有采集警告。定位问题时用 `journalctl -u qdjob-report-collector.service -u qdjob-report-web.service -n 40` 在本机查看服务状态，不公开原始日志。

## 历史查询接口

`GET /api/execution-status` 需登录。`availability` 为 `fresh` 时返回 `mode`（模拟或独立程序）、`state`（调度状态）、`batch`（单批进程状态）及 `exit_code`（已确认的退出码）。未配置 `disabled`、心跳过期 `stale`、文件缺失或异常 `unavailable` 时只返回可用性字段。独立报告未配置 `QDJOB_STATUS_DIR` 时隐藏状态条。状态查询不发送执行命令。

浏览器登录后以 `GET /api/runs` 查询。所有参数可选。例如 `GET /api/runs?trigger=scheduled&issue=attention&page=1&limit=12` 会查出含人工处理项的定时批次。

| 参数 | 取值 |
| --- | --- |
| `day` | `YYYY-MM-DD`，按日志中的启动日期筛选 |
| `trigger` | `manual` 手动、`scheduled` 定时 |
| `outcome` | `complete` 全部完成、`partial` 部分完成、`failed` 失败、`attention` 需处理、`running` 运行中、`unknown` 信息不足、`no_tasks` 无任务执行 |
| `issue` | `attention` 需人工处理、`failed` 失败、`stopped` 主动停止、`unresolved` 缺少任务结果、`blocked_users` 用户受阻 |
| `page` / `limit` | 页码从 1 开始，最大 1000000。每页 1 至 100 批，默认 25 批。 |

`data.total` 为符合条件的批次数，`totals` 为跨页计数，`items` 和 `previews` 为当页详情与预览，`warning` 为采集提示。无效参数返回 400，未登录返回 401，摘要库不可读返回 503。

### 签到结果口径

[日志汇总](QDjob_editor/runtime/run_reports.py)根据「签到任务」的两条完整成功终态细分 `reason`（明细说明）。「今日已签到」表示执行时已完成，「本次签到成功」表示执行器报告本轮成功。两项的 `status` 都保留 `completed`（执行完成），不增加任务数或通知，不推断奖励到账。其他任务出现同样的签到文字、近似文本或附带不明文字时沿用「执行完成」。中途重试不产生终态。

### 任务与奖励结果口径

2026-12-15 的源码候选版沿用原有任务状态和计数。页面的「全部完成」表示执行器记录了所有已启动任务的完成终态。查看任务明细才能了解哪些子任务仍需解锁、哪些奖励有领取记录。下表中的「已领取」只表示执行器报告领取成功，未独立核对账户余额。

| 执行器留下的证据 | 报告明细 | 统计 |
| --- | --- | --- |
| 游戏中心在同一次尝试内依次报告奖励未领取、开始领取、领取成功，随后以「任务已完成」结束 | 游戏奖励已领取 | 完成 |
| 游戏中心以「任务已完成」结束，缺少完整领取记录 | 任务已完成，领取结果未知 | 完成 |
| 游戏中心只记录到奖励未领取或开始领取 | 曾待领取，缺少结果 | 缺少结果，已结束批次为信息不足 |
| 游戏中心已开始领取，明确记录领取失败，同一次尝试以重试耗尽结束 | 游戏奖励领取失败 | 失败 |
| 游戏中心或章节卡明确记录找不到任务，同一次尝试以重试耗尽结束 | 未找到对应任务 | 失败 |
| 广告加点完成可执行子任务，仍有部分需阅读解锁 | 剩余 N 个子任务需阅读解锁 | 完成 |
| 广告加点或天降福利明确返回当前无任务 | 当前无对应任务，具体原因未知 | 完成，不计为禁用跳过 |
| 激励碎片、章节卡、广告加点、天降福利或每日抽奖明确以「任务已完成」结束 | 任务已完成 | 完成 |

中间消息没有用户和任务名称，采集器只按[串行执行顺序](QDjob/task_processor.py)在当前用户、当前任务和明确开始的同一次尝试内使用。重试会清除前一次尝试的证据。只有领取成功消息却缺少任务终态时仍为「缺少结果」。超时、验证中断等保留实际终止原因。未解锁数量仅接受 1 至 999 的 ASCII 十进制整数，拒绝前导零和额外后缀。超出范围时只显示「执行完成」。数据库不保存奖励原文、接口响应或账号名称。

已保存的旧摘要需要由新版采集器读取仍保留的源日志，才能补充这些说明。网页查询本身不会重写历史库。旧库差异可用[只读核对工具](HANDOVER.md#1-只读核对)检查。此前发布的 0.2.0 离线包未包含本轮变更。

## 采集限制、保留和回滚

- 任务明细只读 `manual_run.log`。定时结束证据来自 `webui.log`，支持日期后缀和数字后缀轮转。原版定时任务要求触发时间与批次启动时间精确到同一秒，且能唯一配对。原版手动任务通常缺少结束记录。文件末尾和静默时间均无法证明进程已经结束。
- 采集器检查文件标识、大小及修改时间。发现变化或重启时重新扫描，按本地运行编号或原版的来源与启动秒数去重。大型日志会增加重扫时间。未写完的末行等下一轮再读取，超过 64 KiB 的行忽略。若同批任务被切入无批次头的另一文件，不自动拼接。重启时不自动补跑任务。
- 原版负责日志保留。历史库保留脱敏摘要，无自动过期机制。需要迁移时先停两项服务，备份 `history` 和 `state` 并限制备份访问权限。历史原始日志已过期时，删除摘要库会失去这部分记录。
- 撤回 systemd 部署可执行 `sudo systemctl disable --now qdjob-report-web.service qdjob-report-collector.service`。撤回 Compose 部署可执行 `docker compose -f compose.reports.yml down`。若单独开放过网络规则，仅删除报告端对应规则。两个方式都保留绑定目录和原执行器的计划。

## 调度交接

[调度交接核对与隔离演练](HANDOVER.md)说明如何只读重放历史报告、验证管理端退出后的任务结果，以及如何在隔离环境中演练交接与恢复。原调度和只读网页可以继续独立运行。

## 开发验收

安装报告依赖和 `pytest` 后，在仓库根目录执行 `python -m pytest -q`。测试使用合成日志、临时数据库及模拟子进程。完整判定规则、验收记录和执行接管条件见[二次开发计划](DEVELOPMENT_PLAN.md)。
