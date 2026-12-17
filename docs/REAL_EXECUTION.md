# 二开真实执行器：镜像与独立 Compose

本文说明阶段 6B 的**二开真实执行器**镜像和独立 Compose 项目。它运行本仓库 `QDjob/` 的二开真实源码，不是上游 `janiquiz/qdjob` 发行镜像，也不使用 `--simulate`。模拟执行与统一报告部署仍见 [EXECUTION.md](../EXECUTION.md)、[OBSERVER.md](../OBSERVER.md)；两套项目不共享项目名、镜像、网络、状态或数据目录。

> **范围**：说明真实执行镜像与独立 Compose 的构建、部署、控制、备份和回滚方式。真实生产主机、账号、API 地址、令牌、日志路径和镜像摘要均不记录在公开文档中。
>
> **管理入口**：真实执行器镜像保持 headless（不含 WebUI、不发布端口）；查看执行状态/配置概览与修改验证码识图设置请用独立的[真实执行器管理端](REAL_ADMIN.md)（Compose 项目 `qdjob-real-admin`，端口 `33992`，不启动调度、无手动执行）。

## 与模拟执行的区别

| 项目 | 模拟执行（`compose.execution.yml` / `compose.observer.yml`） | 二开真实执行（本文） |
| --- | --- | --- |
| Compose 项目 | `qdjob-execution` / `qdjob-observer` | `qdjob-execution-real`（独立文件，不 `extends`） |
| 被执行的程序 | `runtime/simulator.py` 虚构任务 | `/opt/qdjob/QDjob/main.py` → `MainApp().run()` 单批真实任务 |
| 网络 | `network_mode: none` | 默认 bridge，可出网；无发布端口 |
| 计划/状态来源 | `/plan` 只读模拟计划 | `/app`（运行目录副本，`runtime`）与 `/state`（监督进程私有） |
| 验证码 | 不需要 | 本地 sidecar `qdjob-tcap-shim`（默认随项目启动） |
| 快照模式 | `mode: simulation` | `mode: executable`，并带 `runner` 标识 |

真实执行器会在每个账号的任务批次前检测福利中心风控等级。检测到 `BanId=1` 时，该账号只运行每日签到并跳过其余任务，账号配置中的“签到任务”开关仍然生效。若签到接口返回项目支持的验证码题型，会通过本地验证码 sidecar 尝试处理，无需旧版 `tokenid`。设备环境风控本身仍可能导致签到失败。`BanId=2` 与无风控账号继续按各自任务开关执行。

## 文件

| 文件 | 作用 |
| --- | --- |
| [Dockerfile.execution-real](../Dockerfile.execution-real) | 真实执行器镜像：监督进程 + 二开 QDjob 白名单 + 构建期 runner manifest |
| [Dockerfile.execution-real.dockerignore](../Dockerfile.execution-real.dockerignore) | 仅允许构建所需文件进入上下文 |
| [requirements-execution-real.txt](../requirements-execution-real.txt) | 真实 QDjob 运行依赖及传递依赖锁定 |
| [compose.execution-real.yml](../compose.execution-real.yml) | 独立 Compose 项目 `qdjob-execution-real`：`executor` + 默认启用的 `qdjob-tcap-shim` |
| [.env.execution-real.example](../.env.execution-real.example) | 环境变量示例（复制为 `.env.execution-real` 后按现场修改） |
| [deploy/real_execution_backup.py](../deploy/real_execution_backup.py) | 真实 runtime/state/reports 的暂停门禁、SQLite 一致性快照、校验与恢复工具 |
| [tests/test_real_execution_backup.py](../tests/test_real_execution_backup.py) | 备份/篡改/拒绝条件测试 |
| [deploy/check-real-execution.sh](../deploy/check-real-execution.sh) | 可重复隔离验收脚本（临时项目/空用户配置；构建镜像、跨分钟定时、报告解析、重启暂停、清理） |
| `docs/REAL_EXECUTION.md` | 本文 |

环境文件与运行数据不要提交；如 `.gitignore` 尚未覆盖 `.env.execution-real`、`execution-real-data/` 等默认路径，请先补充忽略规则。

## 镜像内容与启动契约

基础镜像 `python:3.13-slim`，`WORKDIR /opt/execution`，`ENTRYPOINT ["python", "execution_service.py"]`。镜像内只有以下白名单：

- `/opt/execution/execution_service.py`：候选端监督进程。
- `/opt/execution/runtime/`：`__init__.py`、`cron_rules.py`、`execution.py`、`handover.py`、`execution_status.py`、`service_control.py`、`local_files.py`、`simulator.py` 与 `runner.py`。前 8 个与 [Dockerfile.execution](../Dockerfile.execution) 等价，`runner.py` 为真实执行新增。
- `/opt/qdjob/QDjob/`：`__init__.py`、`main.py`、`QDjob.py`、`Captcha.py`、`enctrypt_qidian.py`、`logger.py`、`push.py`、`task_processor.py`。
  - **不含** `simulation.py`、`requirements.txt`、闭源登录/通信客户端、WebUI 或桌面代码。
  - 真实入口只走 `main.py` 的 `MainApp().run()`；不带 `--simulate`，不启动原 WebUI（`webui.py` 不在镜像内），也不启动内部调度线程。镜像与 Compose 均不发布 33989 或其他端口。
- `/etc/qdjob/runner.json`：构建期用 `runtime/runner.py` 生成的 manifest。
- 依赖：`requests==2.31.0`、`pycryptodome==3.20.0`；传递依赖锁定为 `charset-normalizer==3.4.0`、`idna==3.10`、`urllib3==2.2.3`、`certifi==2024.8.30`（`pycryptodome 3.20.0` 的 Linux 轮子为 `cp35-abi3`，兼容 CPython 3.13）。

构建期 manifest 由下面的命令生成（Dockerfile 中执行；`python` 即官方镜像的 `/usr/local/bin/python`，是符号链接，`runner.py` 已允许解析后可执行的入口）：

```bash
python -I -B /opt/execution/runtime/runner.py manifest \
    --artifact-root /opt/qdjob \
    --cwd /app \
    --version v1.4.7-secondary \
    --argv '["/usr/local/bin/python","-I","-B","-X","utf8","/opt/qdjob/QDjob/main.py"]' \
    --env QDJOB_TCAP_BASE=https://127.0.0.1 \
    --env REQUESTS_CA_BUNDLE=/certs/ca-bundle.pem \
    --output /etc/qdjob/runner.json
```

要点：

- `argv` 必须带 `-X utf8`：`-I` 隔离模式会忽略 `PYTHONUTF8` / `PYTHONIOENCODING`，而二开程序日志是中文。
- `--cwd /app`，即真实运行目录；manifest 未传 `--log`，`load_runner` 取默认 `/app/logs/manual_run.log`（宿主为 `runtime/logs/manual_run.log`）。
- 两个 `--env` 固定写入 manifest：子进程环境只继承白名单宿主变量后再叠加这两项。因此 `/certs/ca-bundle.pem` 必须存在，sidecar 必须在 `https://127.0.0.1` 提供 TLS 服务。
- `--version` 可用 `docker compose ... build --build-arg QDJOB_VERSION=... executor` 覆盖；`artifact_sha256` 是 `/opt/qdjob` 整棵源码树的摘要。运行期 `load_runner` 会重新校验摘要、工作目录与布局，不符即拒绝启动，绝不回退到模拟。
- 启动后 `execution_service.py serve` 仍默认 `paused`；是否调度、何时交接由控制通道决定。
- 构建期会断言依赖版本、Asia/Shanghai 时区、`main.py --help`、8 个真实模块可导入（隔离解释器）、制品内无 `__pycache__`/`*.pyc`，并用运行期同一 `load_runner` 复核 manifest。

## 宿主目录与环境变量

`compose.execution-real.yml` 中 `executor` 的固定命令行：

```text
serve --runner-manifest /etc/qdjob/runner.json --workdir /state --legacy-dir /app \
      --expected-cron "${EXECUTION_CRON:-23 8 * * *}"
```

| 变量（`.env.execution-real`） | 容器内 | 模式 | 说明 |
| --- | --- | --- | --- |
| `REAL_EXECUTION_RUNTIME` | `/app` | RW | 真实运行目录：`config.json`、`cookies/`、`crontab.txt`。验证阶段用隔离受控副本；正式切换停稳旧调度并备份后，可指向原数据目录做原处单写交接（见下）。程序还会在此写 `logs/`、`temp/`、刷新 cookies 并回写 `config.json`。 |
| `REAL_EXECUTION_STATE` | `/state` | RW | 监督进程私有：执行库 `.qdjob-execution.sqlite3`、控制库、锁、心跳与 `.qdjob_run.json`。**不得**给报告网页或采集器挂载。 |
| `REAL_EXECUTION_STATUS` | `/status` | RW | 单向状态快照 `execution.json`；供报告网页**只读**挂载。现有网页读 observer 的 `STATUS_DATA`，切换接线见“日志、状态快照与只读报告”。 |
| `REAL_EXECUTION_CERTS` | `/certs` | RO | `ca-bundle.pem`、`server.pem`、`server.key`；executor 与 sidecar 共用。 |
| `REAL_EXECUTION_UID` / `REAL_EXECUTION_GID` | 运行用户 | — | 默认 `1000:1000`；须对 runtime、state 可写，对 status 可写、对 certs 可读。 |
| `REAL_EXECUTION_IMAGE` | — | — | 默认 `qdjob-execution-real:0.1.0`。 |
| `CAPTCHA_IMAGE` | — | — | 默认 `qdjob-tcap-shim:0.2.0`。 |
| `EXECUTION_CRON` | `--expected-cron` | — | 默认 `23 8 * * *`（上海时区）；必须与 `runtime/crontab.txt` 的唯一一行一致。 |
| `REAL_EXECUTION_STOP_GRACE` | `stop_grace_period` | — | 默认 `2h`。真实批次可能持续十几分钟以上，给足优雅停服时间。 |

容器加固：`read_only: true`、`cap_drop: [ALL]`、`no-new-privileges`、`init: true`、`pids_limit: 128`、`tmpfs: /tmp:rw,nosuid,exec,size=256m`、自定义 bridge 网络（无 `network_mode: none`）、无 `ports`。不挂载 Docker 管理套接字、报告库或原版账号目录；只挂上面四类专用目录（正式切换时 runtime 可指向原数据目录，见下）。

默认宿主目录（未提供 env 时）：`./execution-real-data/runtime`、`./execution-real-data/state`、`./execution-real-data/status`、`./certs`。生产/测试请按 `.env.execution-real.example` 使用 `/srv/qdjob-execution-real/...` 绝对路径。

## 准备真实运行目录

`REAL_EXECUTION_RUNTIME` 是真实运行目录，须包含：

1. `config.json`：真实账号配置；其中 `captcha_service` 保存视觉 API 地址、模型、超时与 Key（sidecar 每次点选读取该文件；也可用 sidecar 的 `TCAP_VISION_*` 兜底）。
2. `cookies/*.json`：账号 cookies（真实凭据，按密钥资料保护）。
3. `crontab.txt`：仅一行五段式计划，必须等于 `EXECUTION_CRON`。
4. 其余原版数据按需由运维一并复制（例如历史日志/图片仅用于人工对照，不是本镜像运行必需）。
5. 属主应为 `REAL_EXECUTION_UID:REAL_EXECUTION_GID`；`state`、`status` 使用新建空目录，同属主。

**验证阶段用隔离的受控副本**（例如 `$base/data/runtime`）：先与模拟/旧服务并行演练，核对交接、日志和报告链。**正式切换**则在先停稳旧调度、完成备份后，可把 `REAL_EXECUTION_RUNTIME` 指向原数据目录，实现原处单写交接；只要旧调度仍在运行，就绝不能与它共用同一运行目录。

从现网复制真实账号数据属于独立的运维变更，需要审批、备份与保护；本仓库不提供自动迁移脚本。运行目录中的 `cookies/`、`config.json` 是真实凭据，备份和权限按密钥资料管理。

交接前还必须满足（否则 `status` 的 `issues` 非空、`activate` 被拒绝）：

- **原调度已停用**：在运行目录放一个普通文件 `.qdjob_schedule_disabled`。该标记只是运维声明，**不会停止任何进程**；必须先确认原版定时/手动入口已停用，否则会双跑。
- `crontab.txt` 可读、仅一行有效计划且与 `--expected-cron` 一致（否则 `changed` / `source_error`）。
- 运行目录没有 `.qdjob_run.json`（旧编辑器在途标记；存在即 `legacy_busy`，应人工核对而不是直接删除）。

## 初始化、构建与首次启动

以下命令以有 Docker 权限的普通用户执行；只有非交互 `sudo` 时在 `docker compose` 前加 `sudo -n`。先按 [captcha_sidecar/README.md](../captcha_sidecar/README.md) 准备证书：

```bash
set -eu
umask 077
base=/srv/qdjob-execution-real
mkdir -p "$base"/{data/runtime,data/state,data/status,backups}
# 证书：可复用已有生产证书，或用 make-certs.sh 生成（SAN 须含 127.0.0.1）。
bash captcha_sidecar/make-certs.sh "$base/certs"
# 然后按“准备真实运行目录”向 $base/data/runtime 放入受控副本、crontab.txt，并设置属主：
#   chown -R "$REAL_EXECUTION_UID:$REAL_EXECUTION_GID" "$base/data"
#   touch "$base/data/runtime/.qdjob_schedule_disabled"   # 仅在确认原调度已停用之后
install -m 600 .env.execution-real.example "$base/.env.execution-real"
# 编辑 $base/.env.execution-real 后：
real_compose() {
    docker compose --env-file "$base/.env.execution-real" -f compose.execution-real.yml "$@"
}
real_control() {
    real_compose exec -T executor python execution_service.py "$1" --workdir /state
}
```

验证码镜像需先存在（本机已有同契约的 `qdjob-tcap-shim:0.2.0` 可直接使用；否则构建）：

```bash
docker build -t qdjob-tcap-shim:0.2.0 captcha_sidecar
```

检查配置、构建并启动（默认同时启动 `executor` 与 `qdjob-tcap-shim`）：

```bash
real_compose config --quiet
real_compose build executor
real_compose up -d --no-build --pull never --wait
real_compose ps
real_control status
```

首次启动的预期：两个容器均为 `healthy`；`status` 返回 `ok: true`、`mode: "executable"`、`state: "paused"`、`plan` 等于计划、`runner` 为 `{"kind":"candidate","version":"v1.4.7-secondary","artifact_sha256":"<64 位 hex>"}`，`execution.state` 为 `idle`。若还没有 `.qdjob_schedule_disabled`，`issues` 含 `legacy_enabled`，属于预期保护。

健康检查 `python execution_service.py health --workdir /state` 只核对实例锁与 30 秒内的心跳，不占用控制通道，也不代表调度已激活或上次执行成功。

## 交接、激活与日常控制

只有确认原版调度已停用、上一批次结果已知、没有其他提交入口后，才申请交接：

```bash
real_control status          # issues 必须为空（crontab 一致、停用标记存在、无 legacy_busy）
real_control activate        # 仅本轮实例取得提交权
real_control manual          # 立即提交一次；返回启动回执与批次 id
real_control status          # 核对 execution.id / state / exit_code
real_control pause           # 撤销提交权，保留在途任务
real_control status          # 核对 safe_to_resume 与 execution.running
```

- 定时只在当前分钟匹配 `EXECUTION_CRON` 时触发，错过的分钟不补跑；`busy`、`duplicate`、`transition_minute`、`expired`、`paused` 等拒绝语义与 [EXECUTION.md](../EXECUTION.md) 相同。
- 控制命令退出码 `0` 表示受理/查询成功，`2` 表示拒绝或需核对，`1` 表示运行环境异常；`offline`/`stale` 表示服务未就绪或心跳过期。
- 真实模式下进程退出码 `0` 只表示子进程正常退出，**不等于**业务全部完成或成功；业务结果以日志/报告口径为准。

## 日志、状态快照与只读报告

- `/app/logs/manual_run.log`（宿主 `runtime/logs/manual_run.log`）：runner manifest 默认日志；监督进程写入批次头、子进程 stdout/stderr 与结束行（含退出码）。采集器已读取该运行日志目录，**不需要**新增多源 collector。
- `/app/logs/qidian.log`（宿主 `runtime/logs/qidian.log`）：二开程序自身业务日志，按午夜轮转；同内容也流入 stdout，因此会同时出现在 `manual_run.log`。
- `/status/execution.json`：监督进程约每 2 秒原子发布；干净停服时撤回。内容形如 `{"observed":...,"mode":"executable","state":"paused"|"active"|"draining","batch":"idle"|"running"|"closed"|"unknown"|"start_error","exit_code":...,"runner":{"kind":"candidate","version":"...","artifact_sha256":"..."}}`；超过 30 秒未更新为 `stale`，非法/损坏为 `unavailable`。
- 报告网页只允许只读挂载 `/status`（`QDJOB_STATUS_DIR=/status`）；**不得**挂载 `/state`、`/app`、certs 或 Docker 套接字。网页侧对 `mode: executable` + `runner.kind: candidate` 显示“二开真实执行”及版本（见报告端实现）。
- **与现有报告网页的接线（切换前必须核对）**：现有只读报告网页（`compose.observer.yml`）读的是 observer 的 `STATUS_DATA` 宿主目录，**不会自动**读取本项目的独立 `REAL_EXECUTION_STATUS`。切换时二选一：
  1. 把 `REAL_EXECUTION_STATUS` 指向 observer 的 `STATUS_DATA` 同一个宿主目录，并**先停掉模拟 `observer-executor`**，避免两个写者写同一个 `execution.json`；或
  2. 保持独立 status 目录，同步把报告网页使用的 `STATUS_DATA` 改指向它（重建/重启 web 使其生效）。
  切换前用 `docker compose ... config` 核对两边实际挂载路径；否则会出现网页看不到真实快照，或模拟执行器与真实 executor 交替覆盖同一快照。
- `/state` 是监督进程私有目录：不要清空数据库或删除运行标记来消除 `unknown`；先停服备份，人工核实批次结果后再决定。

## 验证码 sidecar（默认启用）

`qdjob-tcap-shim` 与 `executor` 同文件、默认启动（没有用 profile 隐藏，因为本地验证码是二开必接项），通过 `network_mode: "service:executor"` 共用网络命名空间，只在共享的 `127.0.0.1:443` 提供 TLS 服务，不向宿主机发布端口。

- 镜像：`${CAPTCHA_IMAGE:-qdjob-tcap-shim:0.2.0}`；源码与接口见 [captcha_sidecar/README.md](../captcha_sidecar/README.md)。
- 挂载：`REAL_EXECUTION_CERTS:/certs:ro`；`REAL_EXECUTION_RUNTIME:/qdjob-data:ro`。
- 环境：`TZ=Asia/Shanghai`、`TCAP_SETTINGS_FILE=/qdjob-data/config.json`、`TCAP_TDC_TIMEOUT=120`。兼容旧生产环境变量兜底：`TCAP_VISION_BASE` / `TCAP_VISION_MODEL` / `TCAP_VISION_KEY` / `TCAP_VISION_TIMEOUT` 由受保护的 env 文件或外部环境注入；为空时不覆盖 `config.json` 的 `captcha_service`。
- 清单里的 `QDJOB_TCAP_BASE=https://127.0.0.1` 与 `REQUESTS_CA_BUNDLE=/certs/ca-bundle.pem` 是构建期固定的；证书 SAN 需覆盖 `127.0.0.1`，且 `ca-bundle.pem` 必须信任 `server.pem` 的签发 CA。
- 视觉 API 地址/模型/Key 写在运行目录 `config.json` 的 `captcha_service`（WebUI 或手工编辑，修改后下一次点选生效）。
- **不要只启动 executor**：`docker compose ... up -d executor` 或单独 `stop qdjob-tcap-shim` 会让 `127.0.0.1:443` 无监听。此时 executor 仍可能显示 `healthy`、服务也能 `paused`，但真实批次一旦触发滑块/点选验证码就会连接失败或 TLS 失败；不会回退模拟。用 `real_compose up -d` 启动整个项目并用 `real_compose ps` 确认两个容器均为 `healthy`。

## 备份、校验与恢复

真实 runtime 包含 cookies、config.json 和运行日志，不能套用只接受模拟数据的 [observer_data.py](../deploy/observer_data.py)。先按“停服、异常与回滚”暂停候选并确认无在途，再使用独立工具：

    python3 deploy/real_execution_backup.py backup --runtime "$base/data/runtime" --state "$base/data/state" --reports "$report_db" --output "$base/backups/real-$(date +%Y%m%d-%H%M%S)"
    python3 deploy/real_execution_backup.py verify --snapshot "$base/backups/real-..."
    python3 deploy/real_execution_backup.py restore --snapshot "$base/backups/real-..." --output "$base/preview-real"
    python3 deploy/real_execution_backup.py verify --snapshot "$base/preview-real"

- 工具独立于模拟备份；runtime 逐文件复制，state/reports 的 SQLite 用 backup API 生成自包含快照，不依赖 WAL 旁路文件。输出目录必须不存在；恢复到新目录且不覆盖；manifest 只做完整性校验，不提供签名，备份目录本身须按敏感资料保护（POSIX 0700/0600）。
- 备份前会读取候选执行库，要求 handover.revision 为空、没有 running/unknown/未确认记录、没有 .qdjob_run.json；开始与发布前各检查一次。工具不持执行器锁，不能替代先 pause 并确认无在途。恢复后先在新目录核对文件哈希与数据库完整性，再按变更流程使用；不能直接覆盖正在使用的目录或数据库。
- 本工具尚未处理旧调度所需的生产目录迁移；正式切换前仍须按变更审批备份 runtime、state、报告库及原计划。

## 停服、异常与回滚

- 正常停服：先 `real_control pause`，`real_control status` 确认无在途（`execution.running` 为 `false` 且结果已知），再 `real_compose stop`（同时停两个服务）或 `real_compose down`。`stop_grace_period` 默认 `2h`，可用 `REAL_EXECUTION_STOP_GRACE` 调整；仅调整等待上限，不改变“必须先暂停并确认”。
- 被强杀/超时（SIGKILL、掉电、宿主机故障）会保留 `running` 记录或运行标记：重启后监督进程核对锁并显示 `unknown`，拒绝新的提交与激活。保留数据库、运行标记和日志，人工核对后再处理，不要自动重跑。
- 更新镜像：`pause` → `status` 确认无在途 → `real_compose down` → 重新 `build executor` → `up -d --no-build --pull never --wait`；重启后仍是 `paused`，需按交接流程重新 `activate`。
- `real_compose down` 只移除容器/网络，保留绑定目录。撤回前先停服并备份 runtime、state 与报告库（状态快照可按需另行保存）。恢复旧调度是单独的生产变更：不要在候选端仍激活时重新启用原调度。

## 构建前静态检查（历史）

构建前在本机（无 Docker）已完成的检查：

- `compose.execution-real.yml`：YAML 解析通过；按 Compose Specification JSON Schema 校验通过（模板变量以示例 env 展开后核对命令行、用户、挂载、tmpfs、healthcheck 与端口）。
- `Dockerfile.execution-real`：COPY 来源均在仓库内且被 `.dockerignore` 白名单覆盖；Dockerfile 中 manifest 的 `argv`/`--env` 与实际 `runner.py` 一致；本地用 `runner.py manifest` 对 8 个真实 QDjob 文件副本成功生成并 `load_runner` 复核（`--simulate` 被拒绝）。
- 依赖：`pip download --only-binary=:all: --python-version 3.13 --platform manylinux_2_17_x86_64 --implementation cp --abi cp313` 能取到 `requests 2.31.0`、`pycryptodome 3.20.0` 及 4 个锁定传递依赖的轮子。
- 8 个真实 QDjob 文件在本地隔离解释器（CPython 3.11 + 本机依赖）中可导入，`main.py --help` 退出码 0。

## 验证记录与未完成闸门

2026-12-15 在局域网 Linux 服务器（Docker 29.6.1）用临时项目、空用户配置与自签测试证书完成隔离验收，未使用生产账号、cookies 或目录：

- 实际构建 qdjob-execution-real:test-6b 成功；镜像内 CPython 3.13 可导入 8 个二开 QDjob 运行文件，main.py --help、manifest 生成与摘要复核通过。
- up --wait 后 executor 与 qdjob-tcap-shim 均 healthy；无发布端口、只读根文件系统、/tmp 可执行；sidecar 通过共享 netns 的 https://127.0.0.1:443/healthz 返回 ok。启动时 paused、issues 为 legacy_enabled；放停用标记后 activate 成功。
- 跨过交接分钟后 manual 生成真实批次并 closed/exit_code=0；日志头为“手动 执行”（无“模拟”），批次 id = 执行 id，runner.artifact_sha256 与构建期 manifest 一致，状态快照与执行库均有 runner 信息。空用户配置没有任务记录，报告按既有规则保守显示 unknown，不当作成功。
- 另一临时项目用 EXECUTION_CRON='* * * * *' 验证激活后下一分钟自动产生一个“定时 执行”批次；docker compose restart executor 后恢复 paused，manual 被拒绝，已完成批次仍可查询。
- real_execution_backup.py 对上述真实批次数据完成 backup→verify→restore→verify；runtime 的 config.json 与 manual_run.log 恢复后逐字节一致。
- 可重复脚本 `bash deploy/check-real-execution.sh --sudo-docker` 在 Linux 主机实跑退出码 0（约 95 秒）：自建临时项目与唯一镜像标签，验证跨分钟“定时 执行”真实批次、报告解析、重启 `paused` 后拒绝手动，并在退出时清理项目/镜像/临时目录；它要求已有 `qdjob-tcap-shim:0.2.0` 且构建阶段可安装锁定依赖。
- Linux CPython 3.13 容器全量回归 354 passed、2 skipped（108.43 秒，只读根、无生产数据、网络仅用于安装测试依赖）；本地 Windows 全量 336 passed、10 failed、10 skipped，10 项失败均为既有符号链接/NOFOLLOW 基线，新增专项测试通过。
- 隔离验收阶段的临时项目、镜像标签与数据在验收后撤回/清理；当时未改现网 qdjob、qdjob-observer*、qdjob-tcap-shim 或计划（当晚实际生产切换另见下节）。

仍未验证、因此 6B **不能算完成**：

- 长任务优雅停服、强制中断 unknown 恢复、真实账号回滚演练；
- 验证码视觉识别偶发“缺口定位失败/no hole contour”后的自动重试稳定性（2026-12-17 出现 1 次，自动重试成功，最终批次 complete，但应继续观察）；
- 新文件/真实 QDjob 源码尚未纳入 0.2.0 离线模拟发行包白名单，发行打包与版本升级另需审批。

## 生产验证记录（脱敏）

- 已在 Linux Docker Compose 环境完成从旧调度到独立真实执行器的切换，并完成配置备份、状态核对和回滚演练。
- 首个完整定时批次暴露了游戏中心新动作链接格式的兼容问题。解析逻辑随后改为跟随服务端重定向，并从服务端返回的候选列表选择游戏。
- 相关单元测试覆盖旧格式与新格式的 URL/重定向处理。随后对游戏中心任务进行了单项验证，确认心跳与领奖流程完成。
- 2026-12-17 08:23 修复后的完整正常定时批次已通过执行服务与报告链路完成：进程正常、退出码 0，报告 outcome=complete（completed=8、failed=0、skipped=0、unresolved=0）；执行库只新增 1 条 closed/exit0，日志只有 1 个定时批次头，报告最新记录 id 与执行 id 一致；游戏中心任务完成心跳并领奖。验证码第一次出现“缺口定位失败: no hole contour”（sidecar 返回 500），自动重试后成功，最终任务均完成；福利中心风控提示为历史常态，未造成最终失败。
- 生产服务器地址、账号、上游请求参数、验证码服务地址、镜像摘要、日志路径和凭据均不写入公开仓库。完整操作应在运维侧受控记录中保存。

本记录只说明已完成的验证类型，不替代部署环境中的最新健康检查、完整批次观察或备份演练。
