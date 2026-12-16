# QDjob 模拟栈 0.2.0 离线发行

适用范围为 Linux amd64 服务器上的 Docker Compose。四个服务使用三个镜像，提供档案管理、模拟执行、日志采集和只读报告。原版生产调度、真实短信、第三方登录和真实业务执行均不在此次发行范围内。

使用 Python 3.11 或更高版本运行发行工具，服务和测试使用归档内的 Python 3.13.18。请在发行目录之外存放环境文件、业务数据和备份。发行包的 SHA-256 应通过可信渠道取得。

## 核验与解包

使用普通用户、Bash、Docker Engine、本机 Docker 构建器和 Compose 插件。示例使用 `sudo -n docker`。用户有 Docker 权限时，移除命令里的 `sudo -n` 和脚本首个参数 `--sudo-docker`。所有命令只操作独立模拟项目，保留原版服务和定时计划。

首次解包可在存有 ZIP 和校验文件的目录中执行以下命令。先用可信渠道提供的指纹核对 `.sha256` 文件。随包清单可发现文件损坏，无法证明来源。每个版本使用全新的目录。

```bash
set -euo pipefail
umask 077
pkg=qdjob-orchestration-0.2.0-linux-amd64.zip
sha256sum -c "$pkg.sha256"
mkdir qdjob-0.2.0
python3 -IB -m zipfile -e "$pkg" qdjob-0.2.0
cd qdjob-0.2.0
python3 -IB deploy/release.py check
```

如果已经有本版本的可信源码，也可从源码根目录直接用 `python3 -IB deploy/release.py unpack "$pkg" --sha256 "$expected" --output /新的解包目录`。`expected` 为完整的 64 位小写 SHA-256。工具在写入前检查整个包、重复路径、白名单、文件类型、大小及指纹，拒绝覆盖已有目录。

`RELEASE.json` 记录版本、逐文件大小和 SHA-256、镜像及安装包。`check` 成功时输出镜像配置 ID。解包目录须与清单一致，额外的 `.env`、日志、缓存或链接都会导致检查失败。用 `-B` 避免写入 Python 缓存。

## 只读比对源码与发行包

2026-12-15 更新的[发行工具](deploy/release.py)新增 `compare` 命令。请从含新工具的可信源码根目录运行。原 0.2.0 正式包内的旧工具没有这个命令。以下指纹只适用于该正式包。

```bash
python3 -IB deploy/release.py compare dist/qdjob-orchestration-0.2.0-linux-amd64.zip \
  --sha256 c4c33bfd6a3b5feb9756c0c404d49cc7b0191bb77571e504bf9b5f52e1cdc090
```

工具先核对整个 ZIP、发行清单和物料锁，再按打包时的换行规则比对同版本白名单文件。结果中 `checked` 是比对文件数，`changed` 只列有差异的相对路径。退出码 `0` 表示一致，`3` 表示有差异，`1` 表示校验失败或文件不可读，`2` 表示命令参数错误。脚本启用 `set -e` 时应单独处理 `3`。

比对过程不会解包或扫描白名单外的本地配置。版本、文件清单或物料锁不兼容时校验会失败。比对无法说明服务器当前运行的镜像版本，也不验证真实业务接口。

## 一次性验收

```bash
bash deploy/test-release.sh --sudo-docker
bash deploy/check-orchestration.sh --sudo-docker
```

第一条命令使用断网、只读的 Linux 容器运行全量测试。第二条命令构建镜像，在随机项目中创建两份虚构档案和一个版本覆盖，跨分钟执行两批模拟任务，检查容器重建、停服备份、两次独立恢复和回滚。该项目不发布端口，四个服务都使用 `network_mode: none`。默认两次恢复均使用本版镜像。

有可信的 8D 旧版源码及其 `wheels/` 时，可额外运行 `bash deploy/check-orchestration.sh --sudo-docker --previous /绝对路径/旧版源码`，验证 `0.1.0 → 0.2.0 → 0.1.0`。旧构建文件使用 `python:3.13-slim`，验收前检查已有标签与本包的镜像 ID 一致。不要为验收替换服务器公共标签。脚本退出时清理随机项目的容器、镜像标签及临时数据。

## 首次部署一个独立的模拟项目

以下示例在当前用户家目录创建独立环境。按需修改项目名、端口和绝对路径。请先确认项目名及对应镜像标签没有其他用途，使用未设置同名环境变量的终端。目录名采用不含空格或特殊字符的简单路径。示例沿用模板中的模拟计划，启动后保持暂停。

```bash
project=qdjob-sim-020
home_dir="$HOME/$project"
state="$home_dir/data"
env_file="$home_dir/stack.env"
mkdir -m 700 "$home_dir"
mkdir -p "$state"/{manager,switches,status,executor/{mock-plan,state/logs},report/{history,state}}
sed -e "s|^ORCHESTRATION_DATA=.*|ORCHESTRATION_DATA=$state|" \
    -e "s/^ORCHESTRATION_UID=.*/ORCHESTRATION_UID=$(id -u)/" \
    -e "s/^ORCHESTRATION_GID=.*/ORCHESTRATION_GID=$(id -g)/" \
    .env.orchestration.example > "$env_file"
printf 'ORCHESTRATION_PREFIX=%s\n' "$project" >> "$env_file"
printf '%s\n' '23 8 * * *' > "$state/executor/mock-plan/crontab.txt"
touch "$state/executor/mock-plan/.qdjob_schedule_disabled"

simulation_compose() {
    sudo -n docker compose -p "$project" --env-file "$env_file" -f compose.orchestration.yml "$@"
}
simulation_compose config --quiet
bash deploy/build-release.sh --sudo-docker "$env_file" "$project"
simulation_compose run --rm --no-deps --pull never manager \
    python webui.py --mode manage --workdir /state --init-password
simulation_compose run --rm --no-deps --pull never web \
    python webui.py --mode reports --workdir /state --init-password
simulation_compose up -d --no-build --pull never --wait --wait-timeout 90
simulation_compose exec -T executor python execution_service.py status --workdir /state
```

分别设置两个不同的管理口令，每个至少 12 位。确认执行器为 `simulation`（模拟）和 `paused`（已暂停）。管理网页和只读报告默认绑定服务器回环地址的 `33993` 和 `33994` 端口，使用受信任的 SSH 隧道访问。日常部署中的网页服务保留 Docker 网络。操作和定时规则见[集成指南](ORCHESTRATION.md)。只在独立模拟目录使用这些命令。

## 停服、备份、升级和回滚

保留原部署的源码、镜像、环境文件和数据。使用原项目的 Compose 参数暂停执行，检查没有在途或未知批次，并在报告中确认最后一批已采集。遇到 `busy`、`unknown` 或报告不一致时先核对记录。`transition_minute` 表示仍在交接分钟内，保持暂停，不要重新提交。

```bash
simulation_compose exec -T executor python execution_service.py pause --workdir /state
simulation_compose exec -T executor python execution_service.py status --workdir /state
# 以上检查通过后再停服
simulation_compose down
```

从 8D 升级时，下面的命令在新版本解包目录执行，`state` 指向原模拟数据根目录，`home_dir` 为它的上级目录。备份工具会检查停服锁、暂停记录、模拟计划、档案字段、SQLite 完整性和报告的批次编号、模拟标记、结束时间及退出码。旧版双目录的 `backup` 命令及第一版备份仍可使用。四服务项目使用 `backup-stack`。

```bash
backup="$home_dir/before-upgrade"
python3 -IB deploy/observer_data.py backup-stack --data "$state" --output "$backup"
python3 -IB deploy/observer_data.py verify "$backup"
python3 -IB deploy/observer_data.py restore "$backup" --output "$home_dir/upgraded"
```

1. 备份含管理口令哈希、目录标记、普通档案和版本覆盖、模拟计划及停用标记、执行数据库、当前及按数字或日期轮转的模拟日志、报告数据库、报告口令哈希及会话密钥。目录权限为 `0700`，文件权限为 `0600`。仅在受控位置保管，禁止与发行包一起分发。额外档案字段会使备份失败，先核对来源，不要删除原数据。
2. 恢复目标必须尚不存在。`status/` 和 `switches/` 初始为空，启动后自动重建。锁、控制请求、会话内状态和临时心跳不恢复。备份不含环境文件。复制原环境文件到新位置，修改 `ORCHESTRATION_DATA` 为恢复路径，设置独立的 `ORCHESTRATION_PREFIX` 和同名项目，保留计划和用户编号。确认各绑定目录都指向新副本。
3. 从新发行目录使用新环境文件构建镜像和执行 `up --no-build --pull never`，沿用已有口令。先确认两个网页可重新登录，核对档案、版本、开关、批次编号和退出码，保持暂停。不要在新旧两套服务之间共享可写目录。
4. 需要回滚时先暂停、核对批次、停掉新版，保留升级后的数据。用同一备份再次执行 `restore`，指定另一个新的目录，如 `"$home_dir/rollback"`。用旧版镜像、旧版 Compose 和指向回滚目录的环境文件启动，复核同一组数据。升级期间新增的记录不会自动合并，需单独核对，避免重复执行。

## 重建离线包

[镜像锁](deploy/python-image.json)分别保存仓库清单摘要、本地镜像配置 ID 和离线归档指纹。构建脚本按配置 ID 查找镜像，缺失时先核验归档，再移除归档中的公共标签并导入。构建使用临时本地标签并关闭拉取，结束后移除临时标签。三个服务镜像只在构建步骤使用锁定的基础镜像，管理端和报告端使用 `pip --require-hashes --no-index` 安装 [8 个运行依赖](requirements-linux.lock)。另有 [4 个测试依赖](requirements-test-linux.lock)。独立源码构建命令的默认参数仍保留。

`materials` 指向含 `python-slim.tar`、`wheels/`、`test-wheels/` 的可信物料目录，也可以使用已核验的解包目录本身。两个安装包目录都按锁文件逐一核对。请把输出写在发行目录外，已有文件不会覆盖。

```bash
materials="$PWD"
python3 -IB deploy/release.py pack --materials "$materials" --output ../first.zip
python3 -IB deploy/release.py pack --materials "$materials" --output ../second.zip
cmp ../first.zip ../second.zip
python3 -IB deploy/release.py verify ../first.zip
```

[打包工具](deploy/release.py)按明确的源码白名单读取，统一换行、顺序、时间和权限。包内保留 [GPL 许可证](LICENSE)。个人配置、账号目录、私有登录组件、运行数据和真实环境文件均在白名单之外。更新源码或物料后应重新审核白名单、检查白名单文件本身的内容并重跑验收。可复现性指同一输入产生逐字节一致的 ZIP 文件，Docker 构建产生的镜像 ID 可随构建环境变化。
