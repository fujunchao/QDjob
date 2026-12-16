# 真实执行器管理端（realadmin）

面向阶段 6B 的**真实执行器**（headless）补充的网页管理入口：查看执行状态与运行配置概览，并直接修改验证码识图（视觉接口）设置。它复用原版 WebUI 的登录、会话、CSRF 与页面框架，但**不启动调度、不提供手动执行**。

> 背景：6B 接管后旧 `qdjob` 容器（旧调度 + 完整编辑器 WebUI）已停止，真实执行器镜像按白名单只含执行文件，不启动 WebUI；报告网页是只读模式。本文的管理端填补"在 QDjob 页面里改验证码设置"的缺口，不改变真实执行器的调度与执行方式。

## 定位与边界

| 模式 | 默认端口 | 用途 | 是否启动调度 / 可执行 | 当前是否本次新增 |
|---|---:|---|---|---|
| `reports` | 33990 | 只读运行报告 | 否 | 已有 |
| `manage` | 33991 | 独立基础管理端（档案/版本/任务开关） | 否 | 已有 |
| `editor` | 33989 | 原版编辑器（完整发行版；含任务/日志/手动执行/验证码设置） | **是（可能启动）** | 已有 |
| **`realadmin`** | **33992** | **真实执行器管理端：状态/配置概览 + 验证码识图设置** | **否** | **本次新增** |

`realadmin` 模式只做以下三类操作：

1. 登录（独立口令、独立 `/state` 工作目录；会话 Cookie 名 `qdjob_realadmin_session`，SameSite=Strict）。
2. 只读展示：
   - 执行服务状态快照（`/status/execution.json`，经 `runtime.execution_status.read_status` 校验与判鲜；超过 30 秒显示`已过期`，不伪装成实时）；
   - 运行配置概览：用户数、各用户启用任务数、Cookies 文件是否存在、`crontab.txt` 唯一计划行及其与 `QDJOB_EXPECTED_CRON` 是否一致；不展示 cookies、tokenid、ibex、推送配置、原始 config.json 或密钥；
   - 验证码视觉接口设置的脱敏视图（`vision_base` / `vision_model` / `vision_timeout` / `vision_key_set`）。
3. 修改验证码视觉接口设置（唯一写操作）：只替换运行目录 `config.json` 的 `captcha_service` 字段，原子写回，其余字段（用户、任务、密钥之外的配置）原样保留。

**不注册、不导入**：调度器、执行服务、手动执行/停止、改计划、任务开关编辑、账号/cookies 修改、升级、日志读取、原版编辑器 API。`QDJOB_REALADMIN_PASSWORD` 或 `.webui_auth.json` 未配置时拒绝启动（不会以无口令模式运行）。

## 架构

```
浏览器 ──> qdjob-real-admin (Compose 项目 qdjob-real-admin, 单服务 web, 容器端口 33992)
             │
             ├─ /runtime  RW   真实执行器运行目录（config.json、crontab.txt、cookies/）
             │                 只读写 config.json 的 captcha_service
             ├─ /status   RO   真实执行器发布的 execution.json（单向状态快照）
             └─ /state    RW   管理端自己的 .webui_auth.json / .webui_secret_key
```

- 只读根文件系统、`cap_drop: [ALL]`、`no-new-privileges`、非 root（默认 `1000:1000`）、tmpfs `/tmp`；不挂 docker socket、执行器私有 `/state`、`/certs`、报告库或账号目录。
- 与执行器不在同一个 Compose 项目，也不共享网络命名空间；管理端故障或停止不影响执行器，执行器也不依赖管理端。
- 镜像由 `requirements-reports.txt`（Flask + waitress）构建，不包含 requests / pycryptodome / 手机登录 / 原版编辑器模块。

## 文件

| 文件 | 作用 |
|---|---|
| [QDjob_editor/webui.py](../QDjob_editor/webui.py) | 新增 `--mode realadmin`、`--runtime-dir`；支持 `--init-password` 初始化真实执行器管理口令 |
| [QDjob_editor/webapp/web_editor.py](../QDjob_editor/webapp/web_editor.py) | 新增 realadmin 分支与独立口令/会话配置、可选来源网段限制 |
| [QDjob_editor/webapp/real_admin.py](../QDjob_editor/webapp/real_admin.py) | 页面与 API：健康、概览、验证码设置（GET/PUT） |
| [QDjob_editor/core/captcha_settings.py](../QDjob_editor/core/captcha_settings.py) | 验证码设置的纯函数校验与 config 写回；与旧 WebUI 共用同一规则 |
| [QDjob_editor/web_templates/real_admin.html](../QDjob_editor/web_templates/real_admin.html) | 管理页面 |
| [QDjob_editor/web_static/real_admin.css](../QDjob_editor/web_static/real_admin.css) | 页面样式 |
| [Dockerfile.real-admin](../Dockerfile.real-admin) / [Dockerfile.real-admin.dockerignore](../Dockerfile.real-admin.dockerignore) | 最小白名单管理端镜像 |
| [compose.real-admin.yml](../compose.real-admin.yml) | 独立项目 `qdjob-real-admin` 单服务部署 |
| [.env.real-admin.example](../.env.real-admin.example) | 环境变量模板 |
| [deploy/check-real-admin.sh](../deploy/check-real-admin.sh) | 临时项目/镜像/目录的隔离验收脚本 |
| [tests/test_real_admin.py](../tests/test_real_admin.py) | 口令/权限/概览/设置保存/网络范围/CLI 回归 |

## API 摘要

除 `/api/health`、`/login`、静态资源和 `/api/auth/login` 外，所有页面与 API 需要登录；写操作还要求 `X-CSRF-Token`。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 公开；`{app:"qdjob-real-admin", version, scheduler:false, manual_execution:false}` |
| POST | `/api/auth/login` | 提交 `{password}`；返回 `csrf_token`；登录后返回 HTML 页面使用 |
| POST | `/api/auth/logout` | 退出（需 CSRF） |
| GET | `/api/overview` | `data.execution`（read_status 结果）、`data.config`（valid/user_count/users/cookies 概括等）、`data.cron`（expression/expected/matches） |
| GET | `/api/captcha-settings` | `{vision_base, vision_model, vision_timeout, vision_key_set}`；不返回明文密钥 |
| PUT | `/api/captcha-settings` | 保存验证码设置；JSON body 同旧 WebUI 的验证码设置接口（`vision_key` 留空保持旧值，`clear_vision_key:true` 清空） |

### 保存规则与安全

- 校验规则沿用旧 WebUI：`vision_base` 必须以 `http://` 或 `https://` 开头；`vision_base` 与 `vision_model` 必须同时为空或同时填写；`vision_timeout` 为 1–600 的整数；密钥不回显，留空保持原值，`clear_vision_key` 清空。
- 保存时先读取当前 `config.json`，仅替换 `captcha_service`，再经 `runtime.local_files.atomic_write_json` 原子写回；`users` 等其他字段不变。
- 配置不存在、为空或不是合法 JSON 对象时：`/api/captcha-settings` 返回 503，保存请求被拒绝且不会覆盖原文件；概览仍返回 200 并在 `config.error` 里显示原因。
- 验证码 sidecar 每次点选识别都会读取 `captcha_service`，**保存后下一次点选即生效，无需重启执行器或 sidecar**；滑块/TDC/PoW 不走视觉接口。
- 图片识别设置只影响点选；改错地址/密钥只影响后续点选，可在页面改回。若需回滚，可在保存前备份运行目录 `config.json`。
- 管理端唯一写入时间为保存操作；不会写 `crontab.txt`、`cookies/`、`logs/` 或执行器 `/state`。
- QDjob 执行器在刷新 cookies 时会回写 `config.json`（正常间隔很长）。如恰逢该瞬间保存设置，存在极小的覆盖窗口；建议在批次空闲时保存（页面展示的候选状态可作参考）。

## 部署（Linux Docker Compose）

以独立部署目录为例（目录请按现场调整；`.env.real-admin` 权限 0600，切勿提交）：

```bash
# 目录结构：/srv/qdjob-real-admin/{releases/<sha>,state,.env.real-admin}
cat > .env.real-admin <<'EOF'
REALADMIN_IMAGE=qdjob-real-admin:<release-tag>
REALADMIN_UID=1000
REALADMIN_GID=1000
REALADMIN_DATA=/srv/qdjob-real-admin/state
REALADMIN_RUNTIME=/srv/qdjob-execution-real/data/runtime
REALADMIN_STATUS=/srv/qdjob-observer/data/status
REALADMIN_BIND=127.0.0.1
REALADMIN_PORT=33992
REALADMIN_NETWORKS=127.0.0.1/32
EXECUTION_CRON='23 8 * * *'
EOF
chmod 600 .env.real-admin

cd releases/<sha>
sudo -n docker build --pull=false -t qdjob-real-admin:<release-tag> -f Dockerfile.real-admin .
docker compose --env-file /srv/qdjob-real-admin/.env.real-admin -f compose.real-admin.yml config --quiet
# 首次初始化独立口令（交互式输入两次至少 12 位；也可用 cat 两次管道输入，见 deploy/check-manage.sh 的写法）
sudo -n docker compose --env-file /srv/qdjob-real-admin/.env.real-admin -f compose.real-admin.yml run --rm web \
  python webui.py --mode realadmin --init-password --workdir /state
sudo -n docker compose --env-file /srv/qdjob-real-admin/.env.real-admin -f compose.real-admin.yml up -d --no-build --pull never --wait --wait-timeout 60
```

- 启动后访问 `https://<管理端域名>/`；健康检查 `GET /api/health`。
- 若 `REALADMIN_PASSWORD` 非空则优先于文件口令（临时排障用）；不要写入仓库或常驻 env。
- `REALADMIN_NETWORKS` 可选：留空不限制来源；填写用于直接发布端口时按来源过滤（必须包含 `127.0.0.1/32` 供容器健康检查）。默认建议只绑定可信网卡或本机回环，并配合现有安全隧道/反向代理。
- 口令轮换：停止容器后移除/替换 `state/.webui_auth.json`（重新 `--init-password`），再启动；不要把口令哈希或会话密钥提交仓库。

### 回滚 / 停用

```bash
cd releases/<sha>
sudo -n docker compose --env-file /srv/qdjob-real-admin/.env.real-admin -f compose.real-admin.yml down
```

停用管理端不影响真实执行器、验证码服务和报告网页；不会撤销已保存的 `captcha_service` 配置。需要回滚配置时，从备份恢复运行目录 `config.json` 的 `captcha_service` 即可。

## 验收

### 自动化

- `tests/test_real_admin.py`：口令/目录隔离、无调度器/无执行路由、概览与敏感字段过滤、状态过期与计划不一致、验证码设置保存/保留密钥/清空/非法输入、配置缺失或损坏不写入、来源网段限制、CLI 初始化与登录。
- `deploy/check-real-admin.sh`：临时项目/镜像/目录验证镜像构建、单容器 healthy、登录与 CSRF、概览与状态快照、设置写回与配置保留、无调度接口、临时资源清理（用法：`bash deploy/check-real-admin.sh [--sudo-docker]`）。

## 验收与部署记录

- `tests/test_real_admin.py` 覆盖独立口令、CSRF、概览脱敏、配置校验与验证码设置保存。
- `deploy/check-real-admin.sh` 使用临时隔离环境检查镜像、登录、状态快照、配置保存和健康检查。
- 真实管理端已在 Linux Docker Compose 环境完成部署验收。生产主机、账号、网络地址、视觉服务地址、镜像摘要和备份路径不公开记录。
- 通过非回环地址访问时，应配置 HTTPS 反向代理或安全隧道，并限制来源网段。不要直接在不可信网络上使用明文 HTTP。

本管理端不支持编辑账号/Cookies/任务开关、读取日志、调度或手动执行、修改口令 UI 或在线升级。
