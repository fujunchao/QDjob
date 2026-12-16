# QDjob 验证码本地 sidecar

`qdjob-tcap-shim` 用来替代上游 QDjob 原先调用的付费识别服务。它实现了 `QDjob/Captcha.py` 需要的三个接口：

| 接口 | 用途 |
|---|---|
| `POST /gettxcollect` | 点选：OpenCV 找候选 + 视觉模型配对，生成轨迹与 TDC |
| `POST /gettxcollectslider` | 滑块：OpenCV 找缺口，生成轨迹与 TDC |
| `POST /gettxpower` | 本地计算 PoW 的 `pow_answer` / `pow_calc_time` |
| `GET /healthz` | 健康检查 |

无需 `tokenid`；`remaining_calls` 恒为 `-1`。TDC 由本地 Node.js + jsdom 执行动态 `tdc.js`，PoW 在本地计算；滑块完全本地。点选在没有配置视觉模型时退回纯 OpenCV 启发式。

动态 TDC 代码来自验证码上游，仍属于不可信输入。容器主服务以受限 capability 读取 TLS 配置和视觉 API 设置，Node 执行前由 `tdc_sandbox` 降为 UID/GID 65534，并启用 Linux Landlock 文件访问白名单、seccomp 网络/进程限制、资源上限和父进程退出联动。Node 只能读取其运行时 `/usr`、少量系统配置和自身 `/proc`，不能读取 `/certs`、`/qdjob-data` 或临时文件。它不能写文件、打开网络 socket 或启动子进程，TDC 所需线程受进程数限制。容器构建会实际运行隔离探针，能力不可用时构建失败。

sidecar 对请求体大小、连接读取时间、并发处理数和 Node CPU/墙钟时间都有限制。线上执行仍要求使用隔离的容器运行时并保持内核及时更新。Landlock/seccomp 不是虚拟机边界，内核或 V8/jsdom 漏洞仍可能带来逃逸风险，动态脚本也仍能读取 Node 进程内存中的输入数据。

## 构建

```bash
docker build -t qdjob-tcap-shim:0.2.0 captcha_sidecar
```

构建需要网络下载 `crack-tcaptcha==0.3.1`（GPL-3.0-or-later）、其 Python/Node 依赖及编译 `tdc_sandbox` 所需工具。当前 Dockerfile 使用 `python:3.13-slim` 多阶段构建；构建期会编译 Linux amd64/arm64 sandbox，并执行文件权限、网络和降权探针。运行内核需支持 Landlock ABI 1 或更新版本及 seccomp，否则镜像构建或 TDC 启动会失败关闭。

## 部署

sidecar 只监听 `127.0.0.1:443`（TLS），需要与 QDjob 共享网络命名空间。仓库根目录的 `compose.captcha.yml` 是可直接叠加到 `docker-compose.yml` 的 overlay：

```bash
# 先准备 ./certs（见下）；视觉 API 在 WebUI「验证码设置」里填写
docker compose -f docker-compose.yml -f compose.captcha.yml up -d --build
```

下面是与现有生产部署一致的 compose 片段（overlay 已包含）：

```yaml
services:
  qdjob:
    # 使用本项目源码时：Captcha.py 默认请求 https://127.0.0.1。
    # 旧版客户端的兼容域名映射由仓库 overlay 配置。
    volumes:
      - ./certs:/certs:ro
    environment:
      - REQUESTS_CA_BUNDLE=/certs/ca-bundle.pem
  qdjob-tcap-shim:
    image: qdjob-tcap-shim:0.2.0
    container_name: qdjob-tcap-shim
    restart: unless-stopped
    user: "0:0"
    read_only: true
    cap_drop: [ALL]
    cap_add: [NET_BIND_SERVICE, SETUID, SETGID]
    security_opt: [no-new-privileges:true]
    pids_limit: 64
    tmpfs:
      - /tmp:rw,nosuid,noexec,size=32m
    network_mode: "service:qdjob"
    volumes:
      - ./certs:/certs:ro
      - ./data:/qdjob-data:ro          # 只读读取 config.json 的 captcha_service
    environment:
      - TZ=Asia/Shanghai
      - TCAP_SETTINGS_FILE=/qdjob-data/config.json
      - TCAP_TDC_TIMEOUT=20
      - TCAP_MAX_REQUEST_BODY=12582912
```

- 在 WebUI「验证码设置」填写视觉 API 地址、模型名和 API Key 并保存；设置写入 `data/config.json` 的 `captcha_service`。sidecar 只读挂载该目录，在下一次点选识别时生效，无需重启。页面不回显已保存的密钥，留空保存会保留原值。
- 也可以使用 `captcha_sidecar/shim.env.example` 的 `TCAP_VISION_*` 环境变量作为兜底（优先级低于 UI 设置）；不要把真实密钥提交到仓库。
- `certs/server.pem` 的 SAN 需同时覆盖 `127.0.0.1` 和（使用旧版客户端时的）上游兼容域名；`certs/ca-bundle.pem` 是系统 CA 与该自签 CA 的合并信任库。
- 如需把 sidecar 放到其他地址，用 `QDJOB_TCAP_BASE=https://host:port` 覆盖 `Captcha.py` 的默认地址，并让 `certs/server.pem` 的 SAN 覆盖该地址。

## 证书

`make-certs.sh` 可生成自签 CA、带 SAN（上游兼容域名 / `localhost` / `127.0.0.1`）的服务器证书及合并信任库：

```bash
bash captcha_sidecar/make-certs.sh ./certs
```

已有生产证书时可复用 `/srv/qdjob/certs`。私钥和任何真实密钥都不要提交到仓库。

## 本地验证

```bash
curl -k https://127.0.0.1:443/healthz
# 在 qdjob 容器内：
curl -k https://127.0.0.1:443/gettxpower -d "prefix=test&md5=0cc175b9c0f1b6a831c399e269772661"
```

## 说明

- 上游 `QDjob/Captcha.py` 里的图像识别/PoW 调用已被本地实现替代，不再需要购买 `tokenid`。
- 视觉 API 地址、模型和 Key 由 WebUI「验证码设置」配置（或 `TCAP_VISION_*` 环境变量兜底）；`pairing.py` 按 OpenAI 兼容的 `/chat/completions` 调用。
- 本目录源码与现有 `qdjob-tcap-shim:0.2.0` 镜像内的 `/app` 文件逐字节一致；仓库 Dockerfile 使用 Python 3.13-slim + nodejs + crack-tcaptcha 重建。
