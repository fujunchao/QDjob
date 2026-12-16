# 独立基础管理端

[管理网页](QDjob_editor/web_templates/manage.html)用来维护最多 3 个普通档案、客户端版本和十类任务开关。它有自己的访问口令、浏览器会话和工作目录。页面不提供手动执行或定时调度，也不修改原版的账号配置和报告库。

| 入口 | 默认端口 | 用途 |
| --- | ---: | --- |
| `--mode manage` | 33991 | 编辑独立管理档案，导出和恢复普通设置 |
| `--mode reports` | 33990 | 查看[只读报告](REPORTS.md)，也是未指定模式时的默认入口 |
| `--mode editor` | 33989 | 使用完整发行版的原版编辑器，可能启动调度 |
| `--mode realadmin` | 33992 | [真实执行器管理端](REAL_ADMIN.md)：查看 6B 真实执行器状态/配置概览、修改验证码识图设置；不启动调度、无手动执行 |

项目以 **Linux 服务器上的 Docker Compose** 为部署和验收目标。服务器只需安装 Docker 及 Compose。浏览器可从其他设备访问，服务端不需要图形桌面、桌面打包工具或宿主机 Python 运行环境。验收脚本额外需要 Bash 和 Python 3。

## 选择管理镜像

- [基础管理](compose.manage.yml)提供档案、版本、任务开关和备份恢复。它不带手机登录组件，网页会提示该功能不可用。
- [可选手机登录](compose.manage.phone.yml)在同一个管理服务上追加网页登录依赖和三个只读文件挂载。两套配置使用不同的镜像标签，可以共用同一份独立管理数据。不要同时启动两个管理实例。

## 在 Linux 服务器上部署

在项目根目录用普通用户操作。第一次部署时，复制[配置模板](.env.manage.example)并按服务器情况填写 `.env.manage`。已有配置请保留。数据目录和可选组件目录都放在源码发布目录之外，避免升级时被覆盖。

```bash
umask 077
cp -n .env.manage.example .env.manage
id -u
id -g
```

将 `MANAGE_UID` 和 `MANAGE_GID` 改成上述两个命令输出的用户编号和组编号。`MANAGE_DATA` 指向该用户可写的独立目录。使用示例路径时，管理员可一次性创建此目录。请勿将它指向原版任务、只读报告或执行服务的数据目录。

```bash
sudo install -d -m 700 -o "$(id -u)" -g "$(id -g)" /srv/qdjob-manage/state
```

在当前终端按需要选择下面**一个**命令入口，之后的 `qdjob_manage` 命令都沿用选定的配置。基础配置无需任何私有组件。

```bash
qdjob_manage() {
    docker compose --env-file .env.manage -f compose.manage.yml "$@"
}
```

如需手机登录，先在 `.env.manage` 中设置 `MANAGE_PHONE_DIR`，指向服务器上已有的受信任组件目录。目录中须有可供容器运行用户读取的 `Login.py`、`enctrypt_qidian.py`、`login_data.json` 三个文件。此目录中的代码会在管理进程中运行，只有受信任的管理员可以修改。请勿将原版工作目录、账号文件、浏览器会话或整个源码树挂入容器。选择以下入口即可启用可选配置。

```bash
qdjob_manage() {
    docker compose --env-file .env.manage -f compose.manage.yml -f compose.manage.phone.yml "$@"
}
```

如果只有 Docker 命令需要提权，函数内的 `docker compose` 可改用 `sudo docker compose`。两个配置都使用同一套启动命令。默认联网安装依赖，已备好下文的离线安装包时，在 `.env.manage` 中设置 `MANAGE_PACKAGES=offline`。

`MANAGE_PACKAGES=locked` 只安装 `requirements-linux.lock` 中的基础网页依赖，不支持与手机登录配置组合；该组合会在构建阶段直接失败，不会产出缺少 `requests` 或 `pycryptodome` 的可选镜像。启用手机登录请使用默认 `online` 或备齐离线包的 `offline`。

```bash
qdjob_manage config --quiet
qdjob_manage build web
# 仅首次使用该管理目录时执行，按提示输入两次至少 12 位的独立管理口令。
qdjob_manage run --rm --no-deps web python webui.py --mode manage --workdir /state --init-password
qdjob_manage up -d --wait web
qdjob_manage ps
```

默认仅发布到服务器 `127.0.0.1:33991`。远程浏览器可通过已有的安全隧道访问，例如在浏览器所在设备执行 `ssh -N -L 33991:127.0.0.1:33991 用户名@服务器地址`，再打开[基础管理页](http://127.0.0.1:33991/)。也可通过受信任的反向代理配置网络访问限制和加密连接。`MANAGE_PORT` 可更改宿主机端口。服务器健康检查 `GET /api/health` 应显示 `qdjob-manage` 和 `scheduler: false`，表示调度关闭。

- **切换配置或升级**时选用对应的 `qdjob_manage` 函数，重新执行构建和 `up -d --wait web`。如需撤销可选组件挂载，选择基础配置后重建服务。运行 `qdjob_manage down` 会停止并移除该管理容器，保留管理数据。
- [镜像构建](Dockerfile.manage)严格使用[文件白名单](Dockerfile.manage.dockerignore)。两种镜像都不复制私有组件、账号配置或执行器。基础镜像使用[网页依赖](requirements-manage.txt)，可选镜像追加[手机组件依赖](requirements-manage-phone.txt)。`locked` 阶段只包含基础网页依赖，检测到手机依赖清单时直接拒绝构建；手机登录镜像使用 `online` 或 `offline`。缺少绑定文件时 Docker 将拒绝启动可选配置，仍可切回基础配置。管理容器以普通用户运行，根文件系统只读，持久化数据写入 `/state`。
- `--init-password` 仅首次生效，保存口令哈希到 `.manage_auth.json`，拒绝覆盖已有文件。也可由部署环境单独设置 `MANAGE_PASSWORD`。它会覆盖文件口令，但不会生成口令文件。管理模式不使用报告端口令 `QDJOB_WEBUI_PASSWORD`。
- 会话密钥仅在进程内，服务重启后需重新登录。`.manage-state` 是管理目录标识，`.profiles.lock` 是文件互斥锁。管理端和报告端使用不同的会话名称。写入操作需登录并通过跨站请求伪造防护（CSRF）校验。页面和管理接口均禁止缓存。

## 档案、版本和备份

1. 在「管理档案」中填写名称和普通备注，可直接选择内置或本地版本。备注和版本修改后点击「保存档案设置」。十类任务开关单独自动保存，写入失败时页面恢复之前的开关状态。
2. 在「版本表」中按版本号和版本编号新增记录或覆盖内置版本的 SDK（软件开发工具包）版本。删除覆盖项会还原内置值。删除仍有关联的纯本地版本前，须先在档案中更换或解除关联。
3. 点击「导出档案」下载 `qdjob-manage.json`。备份包含 `schema` 格式版本、档案名称、备注、版本关联、十类任务开关和本地版本记录。名称和备注按原文导出，请勿填写口令、验证码或个人资料。服务不会附加登录状态、设备信息或管理口令。
4. 恢复时使用**新的管理目录**，先单独初始化管理口令。登录后点击「从备份恢复」，选择导出的 UTF-8 JSON 文件并确认。服务器会先校验格式、字段、开关、唯一性和版本关联，再保存 `versions.json` 和 `profiles.json`。文件大小上限为 64 KiB。已有任意一张表时禁止覆盖，即使表中没有记录。切换目录前可以再次导出，核对两份内容。

损坏的文件会保留。若恢复过程中断或出现写入错误，请先保留原目录和下载的备份，再用新目录重试。管理端不从原版 `config.json` 导入数据，也不会把改动写回原版。普通档案和版本的命令行操作见[档案指南](PROFILES.md)。

## 手机验证码登录

使用可选配置后，[登录适配层](QDjob_editor/webapp/phone_login.py)会检查模块和资源是否可用。显示「组件可用」仅代表本地检查通过。先选关联了软件版本的档案，再填写本人手机号并点击「发送验证码」。若服务要求图形验证，请本人在弹窗中完成。组件加载失败时可以点击「继续图形验证」重试。收到短信后输入验证码，再点击「验证并登录」。

同一号码成功发送后冷却 60 秒。当前实现将验证码验证窗口限制为 5 分钟，每次流程最多允许 5 次错误尝试。临时流程与当前管理会话关联，刷新页面后需重新开始，退出登录会清理该会话的临时流程。验证成功仅表示本次登录步骤完成，管理端不保存账号登录资料，也不会据此执行任务。

本次 Linux 验收使用临时模拟模块和虚构数据，未验证真实短信送达、图形服务或账号登录。实际操作需要浏览器和服务器能连接对应的服务。

## 可重复验收

### Linux 断网容器

准备支持 BuildKit、Compose `!reset` 和健康检查的 Docker 环境。若目标机还没有基础镜像和匹配架构的 Python 安装包，可在同架构的联网 Linux 机器上准备。下列命令同时准备管理端、可选登录镜像和报告端的安装包。

```bash
docker pull python:3.13-slim
mkdir -p wheels
docker run --rm --user "$(id -u):$(id -g)" \
  -v "$PWD/requirements-manage.txt:/requirements-manage.txt:ro" \
  -v "$PWD/requirements-manage-phone.txt:/phone.txt:ro" \
  -v "$PWD/requirements-reports.txt:/reports.txt:ro" -v "$PWD/wheels:/wheels" \
  python:3.13-slim python -m pip download --no-cache-dir --only-binary=:all: \
  -r /phone.txt -r /reports.txt -d /wheels
bash deploy/check-manage.sh --with-phone
```

若仅 Docker 需要提权，可用 `bash deploy/check-manage.sh --sudo-docker --with-phone`。该选项使用 `sudo -n docker`。脚本本身由普通用户运行。

[隔离验收脚本](deploy/check-manage.sh)用随机项目名离线构建管理和报告两张镜像。容器断网、不发布端口，根文件系统只读。脚本用一次性口令初始化服务，在管理容器内经回环地址执行 [HTTP 检查](deploy/check_manage.py)，重建容器后复核持久化，在新目录恢复备份并再次导出。报告镜像独立检查只读路由及管理接口隔离。`--with-phone` 还会构建可选镜像，先确认不含私有文件，再挂载脚本临时生成的三个模拟文件，核实只读权限、模拟登录和导出隔离。脚本不会加载部署使用的 `.env.manage`。省略该参数可只验收基础管理和报告镜像。正常结束时撤销演练容器、镜像和临时目录。

### 浏览器和自动化测试

以下检查仅用于开发和验收，可在具备浏览器运行条件的独立测试环境中执行。Playwright（浏览器自动化工具）只供演练使用，不进入管理镜像。

```bash
python -m pip install -r requirements-tests.txt playwright
python -m playwright install chromium
python -B -X utf8 deploy/check_manage_browser.py
python -B -X utf8 -m pytest -q -p no:cacheprovider
```

[浏览器脚本](deploy/check_manage_browser.py)只连接自行启动的本地临时服务，拦截浏览器外部请求，使用模拟组件和虚构数据。可加 `--screenshots <输出目录>` 保存桌面和手机截图。脚本覆盖创建、编辑、删除、刷新、重启、导出与恢复，模拟图形组件加载失败、重试、短信冷却和校验，并检查 1280、768、375、320 像素宽度。它与默认测试集分开运行。

进一步用例见[管理网页测试](tests/test_manage_web.py)、[临时登录流程测试](tests/test_phone_login.py)和[档案读写测试](tests/test_profiles.py)。
