# QDjob 源码离线演练

从虚构配置运行一批任务，核对进程退出码、任务明细和只读报告。演练复用[任务编排](QDjob/task_processor.py)、[执行监督](QDjob_editor/runtime/execution.py)和[报告采集](QDjob_editor/runtime/run_history.py)。客户端只返回预置结果。无需账号、发行版程序或网络，不发通知，不添加定时计划。

## 本机运行一批

在仓库根目录使用 Python 3.11 或 3.13。监督和采集只用标准库，SQLite 需支持 `json_extract`。以下命令使用[双用户样例](deploy/source-demo.json)，并在当前目录下创建 `source-demo-output`。

```bash
python -I -S -B -X utf8 QDjob_editor/run_source.py --simulate deploy/source-demo.json --output source-demo-output
```

输出一行 JSON，包含批次编号 `id`、退出码 `exit_code` 和各类任务数。正常样例有 2 位虚构用户，启动和完成各 18 项，跳过 1 项。`simulation_date` 为编排使用的日期，`started_at` 和 `finished_at` 为实际运行时间。批次按实际运行日期筛选。可加 `--trigger scheduled` 模拟定时来源，默认值 `manual` 表示手动来源。两者都立即执行一次。

每次指定**尚不存在的输出目录**，父目录需已存在且可写。为防止覆盖旧记录，输出目录已存在时命令返回 `1`。目录中包含以下文件。

| 相对路径 | 用途 |
| --- | --- |
| `work/logs/manual_run.log` | 批次起止标记、模拟日志和退出码 |
| `work/.qdjob-execution.sqlite3` | 监督进程记录的批次编号、状态和退出码 |
| `history/reports.sqlite3` | 网页可只读查询的摘要库，不含用户名 |

只需查看任务日志时，可执行 `python -I -S -B -X utf8 QDjob/main.py --simulate deploy/source-demo.json`。此方式省略监督和报告。完整源码树保留原有无参数业务入口，演练时请显式传入 `--simulate`。离线镜像不含业务客户端，无参数调用镜像里的 `main.py` 会返回 `2`。

## 在浏览器中查看

在独立的 Python 环境里安装[报告依赖](requirements-reports.txt)。下面的命令使用上一步输出和独立的网页状态目录。首次使用交互设置一份演练专用口令，后续启动省略 `--init-password` 那一行。

```bash
python -m pip install -r requirements-reports.txt
python QDjob_editor/webui.py --mode reports --workdir source-demo-output/web --init-password
python QDjob_editor/webui.py --mode reports --workdir source-demo-output/web --report-db source-demo-output/history/reports.sqlite3 --host 127.0.0.1 --port 33992 --no-tray --no-browser
```

打开 [本机运行报告](http://127.0.0.1:33992/run)。列表和详情标有「模拟」，详情显示模拟日期和真实运行时间。网页只读、调度关闭。演练库按一次性归档保存，无需常驻采集器。若后续使用常规采集器接管此库，将恢复 120 秒的采集超时检查。

## 虚构配置与结果

配置是最大 64 KiB 的 UTF-8 JSON 普通文件。顶层必须恰好包含 `simulation`（固定为 `true`）、`date`（`YYYY-MM-DD`）和 `users`（0 至 3 位用户）。每位用户仅支持下列可选字段。整批预检查通过后才开始第一位用户。重复键、未知字段、未知任务或非布尔开关均会拒绝。

| 字段 | 含义 |
| --- | --- |
| `username` | 可选虚构名称，日志及报告只用序号 |
| `readtime` | 是否满足阅读时长任务的前置条件，默认为 `false` |
| `tasks` | 按[任务名称](QDjob/task_processor.py)设置布尔开关，未指定的任务默认开启 |
| `outcomes` | 按任务名选择固定模拟结果。可选 `success` 完成、`timeout` 超时、`attention` 需人工处理、`stop` 主动停止、`failed` 失败。仅签到任务接受 `already_signed` 今日已签到 |

不含时长上报的非周日有 8 项任务。开启时长上报或遇到周日各增加 1 项。禁用项计入跳过，前置条件不满足的任务不计数。模拟客户端每项只尝试一次。超时后结束当前用户，下一用户仍会执行。

| 输入或结果 | 进程退出码 | 报告判定 |
| --- | --- | --- |
| 配置文件缺失或预检不通过 | `2` | 失败，预检查失败，启动 0 项 |
| 用户列表为空 | `0` | 无任务执行 |
| 周日双用户样例 | `0` | 全部完成，18/18，跳过 1 项 |
| 有用户超时，其余任务有完成记录 | `0` | 部分完成，失败与需处理分别计数 |

`0` 表示进程正常结束，业务结果以报告为准。命令用法错误也返回 `2`，参数解析失败时不会创建批次。运行目录、监督或采集异常返回 `1`，请先核对记录。

## Linux Docker 断网验收

使用带 BuildKit 的 Docker 和 Compose。预先在目标机准备 `python:3.13-slim` 基础镜像。单独构建[源码镜像](Dockerfile.source)无需第三方依赖，默认样例随镜像只读提供。运行如下命令即可查看一次性摘要，容器退出后移除临时数据。

```bash
docker compose --env-file /dev/null -f compose.source.yml build source
docker compose --env-file /dev/null -f compose.source.yml run --rm --no-deps --pull never source
```

完整验收还会构建[报告镜像](Dockerfile.reports)。可在联网且与目标机架构一致的 Linux 环境中准备离线安装包，再将 `wheels/` 复制到验收目录。已有匹配的镜像和安装包时直接运行验收脚本。

```bash
docker pull python:3.13-slim
mkdir -p wheels
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD/requirements-reports.txt:/requirements.txt:ro" -v "$PWD/wheels:/wheels" python:3.13-slim python -m pip download --no-cache-dir --only-binary=:all: -r /requirements.txt -d /wheels
```

```bash
bash deploy/check-source.sh
```

仅 Docker 命令需要提权的主机可使用 `bash deploy/check-source.sh --sudo-docker`。脚本新建独立 Compose 项目并禁用构建步骤和运行容器的网络。容器使用非特权用户、只读根文件系统、临时目录，不映射端口。报告镜像使用本地安装包，常规部署仍默认使用原安装方式。

[验收脚本](deploy/check-source.sh)依次验证缺配置、空列表、周日双用户三批。每批独立建库，[网页检查](deploy/check_source_report.py)仅挂载只读摘要，使用临时口令和 Flask 测试客户端核对未登录的 401、只读模式、调度关闭、报告页、批次编号、退出码、模拟日期及任务数。退出时只撤回本次临时项目、镜像和数据。常驻模拟执行服务与生产计划均不参与。

## 自动化回归

```bash
python -m pip install -r requirements-tests.txt
python -m pytest -q tests/test_source.py
python -m pytest -q
```

[源码测试](tests/test_source.py)还覆盖跨目录启动、无副作用导入、四种任务组合、异常分支、多人隔离、重复采集和拒绝覆盖。无参入口兼容性只使用临时空壳验证。本阶段未验证真实登录、任务执行或奖励结果。
