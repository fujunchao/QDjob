# 闭源登录模块逆向记录（core/Login.py）

2026-12-14 · 对象：`janiquiz/qdjob:v1.4.5`（Linux 镜像，Nuitka onefile，Python 3.11）
环境：局域网测试服务器 · 上游编辑器容器 + 自建 HTTPS 拦截（预言机）

---

## 一、镜像能给出什么、不能给出什么

| 项 | 结论 |
|---|---|
| 反编译回 .py 源码 | **不可能**：Nuitka 把 Python 编译成机器码，`stripped`，镜像内无 .py/.pyc，容器无 python 解释器 |
| onefile 运行期解包 | 可以：82MB 解包目录（libpython3.11 / Crypto / PIL / web_templates / certifi …），应用代码仍在 52MB 的 `QDjob_editor_web.bin` 里 |
| 字符串情报 | **极有效**：1180 个应用级标识符 + 全部函数名/局部变量名/常量 |
| 配套数据 `login_data.json` | **已提取**（5930 B），落盘 `QDjob_editor/login_data.json` |
| 行为 | 可当**受控预言机**：用开放源码的编辑器 HTTP API 驱动闭源模块，拦截其出网请求 |

**关键手法**：Nuitka 会把 Python 源码里的字符串/字节常量原样编进 ELF，并按 `\x00` 分隔、带 tag（`a`=标识符、`u`=str、`c`=bytes）。按此解析二进制，等于拿到**函数骨架 + 全部常量**。

---

## 二、已完全破解（与上游逐字节一致）

### 1. `signature` —— ptlogin 系列接口签名

```
明文 = qid | qidth | ts |          （注意结尾有一个竖线）
加密 = 3DES-EDE3-CBC，PKCS5 填充
密钥 = "sewxf03hhz3ew9qcCXMHiDMk"
IV   = "sh331nt1"
输出 = 变体 base64（每 60 个字符插入一个空格）
```

- 对应闭源函数：`core.enctrypt_qidian.encode_signature` → 内部 `sora_secure`
- **验证**：从上游连续取 5 次签名，解密 → 用本实现重新加密 → **5/5 逐字节相同**
- 已落地：`enctrypt_qidian.encode_signature()` / `decode_signature()`

### 2. `password` —— 账号密码登录的密码字段

```
密文 = RSA-1024 / PKCS#1 v1.5 加密 → base64（固定 128 字节）
公钥 = SubjectPublicKeyInfo DER（1024 位，e=65537），以 base64 常量编在二进制里
```

- 对应闭源函数：`core.enctrypt_qidian.encrypt_password`
- **判定依据**：密码长度 1/8/16/32/64/100/117 字节时密文恒为 128 字节；117 字节可用、**118 字节报 `Plaintext is too long.`** → 证明是 v1.5（上限 117）而非 OAEP（上限 86）
- 已落地：`enctrypt_qidian.encrypt_password()`

### 3. 配套数据 `login_data.json`

`phone_data`(40 机型) / `resolution`(10) / `phone_security`(qid_16、qid_36、qid_36_over 模板) / `app_data`(6 个版本)。
上游 `gen_embedded.py` 注释写着「编进二进制，显著提高逆向成本」，实际以明文常量躺在二进制里。

---

## 三、三条登录请求的完整规格（抓包得到）

公共请求头：`User-Agent: okhttp/3.12.6`、`Content-Type: application/x-www-form-urlencoded`、`Referer: http://android.qidian.com`

### 发送验证码 `POST https://ptlogin.yuewen.com/sdk/sendphonecode`
```
areaid=30&format=json&returnurl=http://www.qidian.com&source=1000009&ticket=0&auto=1
&type=1&appid=12&phone=<手机号>&needRegister=1&ibex=<...>
&osversion=Android14_<版本>_<versioncode>&version=<versioncode>&sdkversion=<sdkversion>
&devicename=<机型名>&devicetype=<品牌_型号>&signature=<encode_signature>
&referer=http://android.qidian.com&autotime=30
```
另有 `Cookie: ywguid=;ywkey=;`

### 验证码登录 `POST https://ptlogin.yuewen.com/sdk/phonecodelogin`
```
areaid=30&phonekey=<上一步 sessionKey>&format=json&phonecode=<验证码>
&returnurl=http://www.qidian.com&source=1000009&ticket=0&auto=1&appid=12
&phone=<手机号>&autotime=30&ibex=<...>&osversion=...&version=...&sdkversion=...
&devicename=...&devicetype=...&signature=...&referer=...
```

### 账号密码登录 `POST https://ptlogin6.qidian.com/sdk/staticlogin`
```
areaid=30&format=json&returnurl=http://www.qidian.com&source=1000009&ticket=0
&username=<账号>&auto=1&appid=12&autotime=30&password=<encrypt_password>
&osversion=...&version=...&sdkversion=...&devicename=...&devicetype=...
&ibex=<...>&signature=<...>&referer=...
```

### 差分实验得到的结论
- `signature` **只依赖 qid/qidth/ts**：改手机号、机型名、版本、android_id 均不影响
- 分组大小 8 字节（qid[7] 影响第 0 块、qid[8] 影响第 1 块）→ 8 字节分组密码，与 3DES 一致
- `ibex` 每次不同（含时间戳），设备任一字段变化都会变

---

## 四、闭源模块的完整 API 骨架（从常量表还原）

`core/Login.py`：

```
QDLoginBase.__init__ / init_device_info / gener_user_agent
  _render_ibex_template(tmpl, ts)     # 把模板里的 {TS}/{VER} 换成真实值
  gener_ibex / gener_ibex_over(ts)
  gener_signature / gener_QDInfo / gener_QDSign
  get_captcha / login_druidv6 / ptlogin_checkstatus / logout_ptlogin
QDLogin_PhoneCode.__init__ / send_phonecode / check_phonecode / main_phonecode
QDLogin_Password.__init__ / static_login / login_with_captcha / main
```

`core/enctrypt_qidian.py`：

```
data_convert / encode_QDInfo / encode_QDSign / encode_ibex
encode_signature / encrypt_password / getborgus / md5_hash
sora / sora_init / sora_secure / signature / r1 / r1_init
```

常量对照：

| 函数 | 常量 |
|---|---|
| QDSign | key `{1dYgqE)h9,R)hKqEcv4]k[h`，iv `01234567`，前缀 `Rv1rPTnczce|`，尾 `|f189adc92b816b3e9da29ea304d4a7e4` |
| SDKSign | key `8YV#U2Butm,VutR2B_W[*}6t`，iv `01234567`，前缀 `qYJ]Q9FYhq?|` |
| sora_secure / signature | key `sewxf03hhz3ew9qcCXMHiDMk`，iv `sh331nt1` |
| r1 | key = `bytes.fromhex("B631D0F9A9FF8BD1B631D0F9")`（12 字节） |
| QDInfo | key `0821CAAD409B8402` + `0821CAAD`，iv 全零 |

---

## 五、尚未破解

1. **从设备信息生成 `ibex`**：`getibex` / Sora 设备指纹生成仍未复刻。`encode_ibex` / `decode_ibex` / `getibex_byibex` 已于 2026-12-15 复现（第十五节）：抓包 ibex 可解出 58 段明文，只把第 2 段 ts 更新后重编码。ibex = base64url(328 字节密文 + 32 字符 borgus)，`borgus = encrypt_borgus(明文)`。
2. **`sora` 设备指纹 JSON**：完整字段表已从常量还原（deviceModel/deviceBrand/isFridaByPort/isRootByMagisk… 上百个字段），生成逻辑待复刻。
3. **`login_druidv6`**（`/argus/api/v2/user/login`）与登录成功后的 cookie 处理。
4. **`static_login` 返回 `captcha` 后的 `checkcodelogin`**（`loginType=23`）。

---

## 六、验证策略

| 层 | 做法 | 状态 |
|---|---|---|
| 签名 | 同一输入分别跑本实现与上游，逐字节比对 | ✅ signature 5/5 |
| 密码 | 长度边界测试证明 v1.5；输出长度 128 字节一致 | ✅ |
| 请求 | 同设备跑两边，比对完整表单字段 | 部分（完整 getibex 未复现；getibex_byibex 见第十五节） |
| 真机 | 用能收短信的号码完成一次真实登录 | 待做 |

---

## 七、预言机复现步骤

1. 起上游编辑器容器：`QDjob_editor_web --no-browser --no-tray --port 33989`
2. 容器 netns 把 443 重定向到自建裸 TLS：
   `nsenter -t <pid> -n iptables -t nat -A OUTPUT -p tcp --dport 443 -j DNAT --to-destination <host>:8443`
   （宿主机 INPUT 默认 DROP，需放行 `docker0 → 8443`）
3. 自建服务按 SNI 现场签发证书；把 CA 追加进运行时解包目录的 `certifi/cacert.pem`
4. 响应体从文件读，可逐次更换以推进流程
5. 用编辑器 API 驱动：先取 CSRF（页面 `meta[name=csrf-token]` + Cookie），再调
   `POST /api/login/device`、`/api/login/phone/sendcode`、`/api/login/phone/verify`、`/api/login/password`

> 整轮请求全部终止在拦截服务器上，**没有向起点发出真实短信**。

---

## 八、Login 模块实现状态（2026-12-14 收尾）

新增 [QDjob_editor/core/Login.py](QDjob_editor/core/Login.py)，按上游闭源的 API 形状实现：

```
get_random_phone()                     # 从 login_data.json 随机生成设备
QDLoginBase
  init_device_info / gener_user_agent / gener_ibex_over
  gener_signature / gener_QDInfo / post
  login_druidv6 / ptlogin_checkstatus / logout_ptlogin
QDLogin_PhoneCode(phonenum)
  send_phonecode(session_key, randstr, ticket) -> (status, data)
  check_phonecode(session_key, code) -> bool
  main_phonecode(code)
QDLogin_Password(account, password)
  static_login() -> (status, data)
  login_with_captcha(session_key, randstr, ticket) -> bool
  main()
```

### 与上游的逐字段比对（同一设备、同一手机号）

| 字段 | 上游 | 我们 | 结果 |
|---|---|---|---|
| areaid / format / returnurl / source / ticket / auto / type / appid / phone / needRegister / referer / autotime | 同 | 同 | ✅ 全部一致 |
| osversion | Android14_7.9.420_1656 | 同 | ✅ |
| version / sdkversion | 1656 / 401 | 同 | ✅ |
| devicename | realme GT Neo5 | 同 | ✅ |
| devicetype | **REALME**_RMX3706 | 同（品牌大写后拼接） | ✅ |
| signature | … | 用上游的 ts 重算 | ✅ **逐字节相同** |
| ibex | 480 字符 | 用 getibex_byibex 更新第 2 段 ts 后重编码 | ✅ 2026-12-15 |

### ibex 的处理

上游 ibex 由闭源 `libnib` / Sora 设备指纹生成；2026-12-15 已复现其中的编码层：`encode_ibex` / `decode_ibex` 是 AES/DES-CBC 双轮（见第十五节），`getibex_byibex` 可把抓包 ibex 的第 2 段 ts 换成新值再编码；从设备 JSON 生成指纹的 `getibex` 仍未复现。
按产品设计 ibex 是「一次抓取、长期复用」的设备指纹，因此 `init_device_info` 支持三种来源：

1. `device["ibex"]` —— 直接给抓到的值
2. `device["ibex_template"]` —— 模板，运行时替换 `{TS}` / `{VER}`
3. 兜底：环境变量 `QDJOB_IBEX`，或包目录下的 `ibex.txt`

生产容器里 `[生产账号代号已脱敏]` 账号已有一份 480 字符的 ibex 与 251 字符的 UA，可直接复用。

### 尚未验证

- 真实服务端是否接受我们的 `signature`（需要一次真实登录；`checkstatus` 无会话时返回失败，不能作为判据）
- `login_druidv6` 的请求体（当前按常量猜测）
- 图形验证码分支（`get_captcha` 未实现）

---

## 九、线上验收（2026-12-14 12:0x，真实请求）

用生产账号同一手机号 `[生产手机号已脱敏]`、生产容器里的真机 ibex（480 字符）与设备档案（Xperia SO-04J），
直接向 `https://ptlogin.yuewen.com/sdk/sendphonecode` 发真实请求。

### 服务端返回（原始）

```json
{"code":0,
 "data":{"sessionKey":"[会话密钥已脱敏]",
         "imgSrc":"https://turing.captcha.qcloud.com/TCaptcha.js",
         "nextAction":11,"alk":null,"alkts":null,"needSecureCookie":true},
 "message":"","sk":"[会话密钥已脱敏]","st":1797220961}
```

### 结论

| 项 | 结果 |
|---|---|
| `code: 0` | ✅ **起点服务端接受了我们算的 signature 与 ibex** |
| `nextAction: 11` | 下一步需要**腾讯 TCaptcha 图形验证码**，通过后才真正发短信 |
| 短信 | 未发出（被验证码闸门拦住） |

### 响应格式（与之前猜测的不同，已修正解析）

- 顶层用 `code`（不是 `returnCode`），`data.nextAction` 是**数字**：`11` = 需图形验证码
- `sessionKey` 在 `data` 里
- 解析函数 `_parse_api_response` 已同时兼容两种形状

### 图形验证码（登录与任务风控是两条链路）

- **登录 TCaptcha**（`nextAction=11`）：WebUI 在浏览器内加载腾讯 `TJCaptcha.js`，用户完成后把 `randstr`/`ticket` 回传给 `Login`（`sig`/`code` 见第十一节）。它和任务风控的 `tokenid` 无关。
- **任务风控 TCaptcha**（`RiskConf.BanId=2`）：上游原先把识别交由第三方付费 tokenid 服务；本仓库已用 [captcha_sidecar](captcha_sidecar/README.md)（容器 `qdjob-tcap-shim`）本地实现其 `/gettxcollect`、`/gettxcollectslider`、`/gettxpower` 三个端点，并复用生产 `/srv/qdjob/certs` 与共享 netns；见第十六节。

因此「闭源代码复现」的边界是：
- ✅ QDSign、SDKSign、QDInfo、密码边界及特定请求被服务端接受的情况已有验证。线上请求复用了生产容器中既有的 ibex 和 UA；ibex 编码/刷新见第十五节，但从设备信息生成 Sora 指纹仍未复现，也不代表全部请求字段已复现。
- ✅ 任务风控 TCaptcha —— 本地 captcha_sidecar 实现（第十六节），不再依赖付费 tokenid。
- 登录 TCaptcha 的最后一环仍以第十一节 `sendphonecode` 实测为准。

---

## 十、结论：生产走的是「抓包 cookie」，不是手机验证码登录

### 原版确实有手机验证码登录，但生产不用

| 事实 | 证据 |
|---|---|
| 闭源 `core/Login.py` 里有 `QDLogin_PhoneCode`（`send_phonecode` / `check_phonecode`）与 `QDLogin_Password` | 二进制常量表 |
| 开源编辑器也暴露了 `/api/login/phone/sendcode`、`/api/login/phone/verify`、`/api/login/password` | `QDjob_editor/webapp/web_editor.py#L748` |
| **但生产账号用的是「手动填 cookies」** | `web_service.do_manual_save`；`/app/cookies/[生产账号代号已脱敏].json` 是抓包导入的 |
| 配置里的 `usertype: captcha` / `tokenid` **不是登录用的** | `QDjob.py#L629 _solve_captcha` 读的是任务风控 `RiskConf` 的 `BanId`/`CaptchaAId` |

### 用抓包 cookie 直接验收（已通过）

拿生产账号的 cookies + 我们的 `enctrypt_qidian` 模块打真实接口：

```
GET https://druidv6.if.qidian.com/argus/api/v1/user/getprofile
headers: tstamp / QDInfo(重算) / QDSign / borgus / Cookie(14 项)

→ HTTP 200
→ {"Data":{"Nickname":"[生产账号昵称已脱敏]", ...}}
```

**结论：QDInfo 重算 + QDSign + borgus 在真实账号上完全可用。**

### 手机验证码登录的现状

- 代码已完整实现（`QDLogin_PhoneCode` / `QDLogin_Password`），请求字段与上游逐字段一致
- `signature` 与 `ibex` 已被线上接受（`code: 0`）
- 卡在最后一步：TCaptcha 能解出 `ticket`（腾讯侧 `code 0`），但回传 `sessionKey+randstr+ticket` 后服务端仍要求验证码
- 反复尝试触发了账号级限流：`code: -11060「当前账号已被禁止发短信,请稍后重试」`
- **这条路径不是生产依赖**，因此不阻塞交付；后续想继续，需等限流解除后一次性验证正确的回传格式（候选：顶层 `sk`/`st`、`randStr` 大小写、独立提交端点）

### 环境清理

- 已删除宿主机 `iptables INPUT -i docker0 --dport 8443 ACCEPT` 临时放行规则
- 已停止 `qdoracle` 容器与本地拦截服务（`fake_tls2.py` / `mitm_proxy.py`）
- 生产容器 `qdjob` 全程未改动

---

## 十一、手机验证码登录：端到端打通（2026-12-14 14:15）

### 关键修正：验证码回传字段名

用预言机（让闭源模块自己构造请求）抓到它真正提交的字段：

```
...&ticket=0&...&sig=<TCaptcha ticket>&code=<randstr>&sessionKey=<sessionKey>
```

- `ticket` 字段**永远是 `"0"`**
- **`sig`** = TCaptcha 的 ticket
- **`code`** = randstr

之前误用 `ticket=<ticket>` + `randstr=<randstr>`，服务端看不到票，永远回 `nextAction: 11`。

### 完整链路（已实测通过）

| 步骤 | 结果 |
|---|---|
| 1. `sendphonecode`（无验证码） | `code:0` + `nextAction:11` + `sessionKey` |
| 2. 解 TCaptcha（aid `1600000770`，本地 shim） | `code:0` + `randstr` + `ticket` |
| 3. `sendphonecode`（带 `sig`/`code`/`sessionKey`） | `True`，**短信真实发出**，返回**新的 sessionKey** |
| 4. `phonecodelogin`（新 sessionKey + 验证码） | `code:0` + `ywGuid`/`ywKey`/`ywopenid`/`alk`/`alkts`/`ywlt` |
| 5. 用这些 cookies 调 `getprofile` | **HTTP 200 + 「[生产账号昵称已脱敏]」** |

**两个坑**：
1. 第 4 步必须用**第 3 步返回的新 sessionKey**（用第 1 步的会得到 `code:-11007`）
2. 验证码一次性；传错 sessionKey 会白白浪费掉

### login_druidv6 的现状

上游这一步的请求体未复现，猜测的请求返回失败。一次线上测试表明，第 4 步取得的 `ywkey`/`ywguid` 可用于调用 druidv6 并成功读取档案。这只验证了特定已认证会话的可用性，不能替代请求体复现。2026-12-15 的代码修正又为失败回退增加了前置登录确认条件，见下方记录。

> 2026-12-15 复核修正：裸 cookie 不再单独作为成功依据。仅当此前手机验证码/密码登录接口严格确认成功且当前同时持有非空 `ywkey`、`ywguid` 时，`login_druidv6` 才允许在接口失败时复用该已确认登录态；详见第十二节。

### 最终状态

| 能力 | 状态 |
|---|---|
| QDSign / SDKSign / QDInfo | ✅ 线上 200 |
| signature（登录） | ✅ 逐字节一致 + 线上接受 |
| password（RSA-1024 v1.5） | ✅ 长度边界验证 |
| 手机验证码登录（发码→验证码→登录） | ✅ **端到端打通** |
| 登录后调用业务接口 | ✅ 200 + 真实数据 |
| 图形验证码 | ✅ 依赖本地 tcap-shim（上游同样外包） |
| login_druidv6 请求体 | ⬜ 未复现，但不影响可用性 |
| getborgus | ✅ 2026-12-15 预言机复现（第十三节） |
| getsignature | ✅ 2026-12-15 预言机复现 + 真实 checkstatus（第十四节） |
| ibex 编码/刷新（getibex_byibex） | ✅ 2026-12-15 预言机复现（第十五节） |
| 从设备信息重建 ibex（getibex / Sora） | ⬜ 未复现；任务路径用抓包 ibex 刷新即可 |

---

## 十二、2026-12-15 严格校验与能力边界修正

复核发现三个实现缺口：`login_druidv6` 把 `False == 0` 与裸 cookie 存在当作成功；未知 `nextAction` 会被当成成功；`getborgus`/`getsignature` 的 MD5 兜底和空 `ibex` 原样透传会让调用方误以为原版算法已经复现。已按失败关闭原则修改：

1. **ptlogin 响应**：要求 HTTP 2xx；`code`/`returnCode` 必须是严格的整数 `0` 或字符串 `"0"`（拒绝 `False`/`True`/非零/冲突字段）；`nextAction` 只接受缺失/`None`/空串/`0`/`"0"` 为成功，`11`/`"11"`/`"captcha"` 为图形验证码，其余一律失败。`send_phonecode`、`check_phonecode`、`static_login`、`login_with_captcha` 都不再按 truthy 放行，`check_phonecode` 与 `login_with_captcha` 也不再把 `captcha` 当成功；`ptlogin_checkstatus` 同样要求 HTTP 2xx 且 `returnCode` 严格为 `0`/`"0"`。
2. **druidv6 登录态**：`login_druidv6` 只接受 HTTP 2xx 且 `r`/`code` 严格为 0 的明确成功；接口失败时，仅当先前由严格成功的手机验证码/密码登录接口确认过登录态，且当前 `ywkey` 与 `ywguid` 同时非空，才返回成功。仅存在任一 cookie、非 2xx、非 JSON 或错误响应都返回失败。
3. **当时未复现的加密函数**：`getsignature` 与 `getibex_byibex` 当时走失败关闭或原样透传，已于 2026-12-15 用预言机复现（getborgus 第十三节、getsignature 第十四节、getibex_byibex 第十五节）。现在源码任务路径仍需真实抓包 `ibex` 作为输入（`getibex_byibex` 会更新其 ts 后重编码）；这不代表从设备信息生成 Sora 指纹或全部原版任务 API 已兼容。
4. **Docker 镜像**：`Dockerfile.manage` 的 `locked` 阶段只安装 `requirements-linux.lock` 的 8 个基础网页依赖，检测到 `MANAGE_REQUIREMENTS != requirements-manage.txt` 时直接构建失败；手机登录镜像必须使用 `MANAGE_PACKAGES=online` 或 `offline`。

本次线上记录仍只证明特定账号、设备和接口接受了当时的请求；`QDSign`/`SDKSign`/`QDInfo` 的逐字节或单一 `getprofile` 验收不能外推为原版全部任务接口兼容。以上修正对应 `tests/test_login_strict.py` 的模拟响应与加密回归测试、`tests/test_phone_login.py` 的临时登录流程测试，以及 `tests/test_release.py` 的 `locked` 组合检查。`test_login_strict.py` 依赖源码树中的闭源登录组件，不在离线发行白名单内；`test_phone_login.py` 保留不依赖该组件的流程用例，随发行包一起回归。

---

## 十三、2026-12-15 getborgus 预言机复现

状态：**getborgus / encrypt_borgus / data_convert / calc_crc / calc_index 已复现并用 v1.4.5 预言机验证。**

### 预言机方法

- 隔离起 `janiquiz/qdjob:v1.4.5` 容器 `qdoracle`，工作目录是生产 data 的副本（不动生产 qdjob）。
- 容器 netns 把 443 DNAT 到宿主机自建 TLS（8443）；CA 追加到 Nuitka 解包目录的 `certifi/cacert.pem`；响应文件可自定。
- 通过编辑器 API `POST /api/users/<user>/check` 触发 `getprofile`（data={}）和 `risk/check`（data={"appId":"1999"}），从 `tstamp` / `borgus` 头取样本。
- 再用 gdb 的 `Py_AddPendingCall` 往已运行的上游进程注入统计代码，包住 `encrypt_borgus` 和 `Crypto.Hash.MD2/MD4/MD5` 的构造函数，看到中间串和三次摘要链。

### 算法（逐字节一致）

1. `getborgus(ts, data, versioncode, qid)`：复制 data，加入 `clienttype='1'`、`qimei=qid`、`versioncode`、`tstamp=ts`（覆盖同名键）→ `data_convert` → `encrypt_borgus`。
2. `data_convert`：键转小写并按字典序；值经 `_custom_quote` 只对 ASCII 做 URL 转义，非 ASCII 原样保留；safe = `@*[]\{\} ":,`（去掉空格）。
3. `encrypt_borgus(bytes)`：`crc = zlib.crc32(bytes)`；`index_1 = crc % 3`；`index_2 = (crc >> 8) % 3`；算法表 `[MD2, MD4, MD5]`；`h1 = alg[index_1].new(data).digest()`；`h2 = alg[index_2].new(h1).digest()`；`h3 = alg[index_2].new(h2).digest()`；返回 `h3.hex()`。

### 验证

- 8 条真实抓包 `getborgus`（ts 不同、data={} / data={"appId":"1999"}）逐字节一致。
- 6 条任意 qid/中文/None/list/冲突字段的 data 序列化压力向量，逐字节一致。
- 多组直接 `encrypt_borgus` 向量（空串、abc、hello 等）一致。
- `tests/test_login_strict.py`：52 passed。
- 代码：`QDjob/enctrypt_qidian.py` 与 `QDjob_editor/core/enctrypt_qidian.py` 同步；不再要求 QDJOB_ALLOW_UNVERIFIED_CRYPTO。
- 真实服务端验证：用新 `getborgus` 发 `getprofile`（ts=1797329212424，borgus=0d97a730bc3d9fde2c0e2a8df6eb37a4）→ HTTP 200、Result 0、有 Nickname。
- 未完成：从设备信息生成 ibex（getibex / Sora）仍未复现；`getibex_byibex` 的抓包刷新见第十五节。

---

## 十四、2026-12-15 getsignature 预言机复现

状态：**getsignature 已复现并用 v1.4.5 预言机验证。**

- 同一隔离 oracle，用 gdb `Py_AddPendingCall` 调用 `core.enctrypt_qidian.getsignature(ts, qid)` 取输出（无需网络）。
- 用已知 `_LOGIN_SIG_KEY` / `_LOGIN_SIG_IV` 解密输出，明文为 `qid|qid|<int(ts)//1000>|`；即 `getsignature(ts,qid) == encode_signature(qid, qid, str(int(ts)//1000))`。
- 边界实测：999→0、1000/1001/1999→1、2000→2；1797329212424→1797329212；int 类型的 ts 结果一致。共 10 条 ts 向量 + 2 条真实 qid 向量。
- `tests/test_login_strict.py` 53 passed。
- 调用点只有 `QDjob.ptlogin_checkstatus`；`encode_signature` 的接口签名仍保持 `(qid, qidth, ts)` 不变。
- 真实 checkstatus 验证（生产 cookies，只读）：valid signature → HTTP 200、`code=0`（data 有 appId/areaId/ywGuid/autoLoginSessionKey 等）；bad / empty signature → HTTP 200、`code=3`「登录失败，请稍后重试」。说明服务端确实校验 signature，且本实现被接受。

---

## 十五、2026-12-15 getibex_byibex 预言机复现

状态：**`getibex_byibex` / `encode_ibex` / `decode_ibex` / `encrypt_ibex_aes` / `encrypt_ibex_des` / `decrypt_ibex_*` 已复现，并与 v1.4.5 预言机逐字节一致。**

### 结构与方法

- 抓包 `ibex`（生产 480 字符）= `base64url(328 字节密文 + 32 字符 borgus)`；`borgus = encrypt_borgus(明文)`。
- 解码明文是 `|` 分隔的 58 段，第二段（index 1）是 13 位毫秒时间戳；其余字段解码后保持不变。
- 同一 oracle 用 gdb `Py_AddPendingCall` 直接调用 `decode_ibex / encode_ibex / getibex_byibex`；包 `DES.new/AES.new/pad/unpad` 看到密钥与轮次。
- 预测校验：各明文的 `borgus` 经 `calc_crc` 后，第一轮取 `crc % 2`，第二轮取 `(crc >> 4) % 2`；`0 → AES`，`1 → DES`。覆盖 AD/DA/AA/DD 四种组合。
- `encrypt_ibex_aes(data, borgus)`：`AES.new(borgus.encode(), AES.MODE_CBC, key[:16])`，PKCS#7 pad 16 字节。
- `encrypt_ibex_des(data, borgus)`：`Crypto.Cipher.DES.new(borgus.encode()[:8], DES.MODE_CBC, key)`，PKCS#7 pad 8 字节（不是 3DES）。
- `encode_ibex(ibex_init)`：`borgus=encrypt_borgus(ibex_init)` → 两轮所选 CBC 加密 → `base64.urlsafe_b64encode(密文 + borgus.encode()).decode()`。
- `decode_ibex(ibex)`：拆分密文/borgus → 按相反轮次（先第二轮、再第一轮）解密并 unpad → UTF-8 文本。
- `getibex_byibex(ts, ibex)`：`decode_ibex` → `split("|")` → `parts[1]=str(ts)` → `encode_ibex("|".join(parts))`。

### 验证

- 生产抓包 480 字符 → 解码 314 字符 / 58 段（第 2 段 1797046886420）；`getibex_byibex("1797329600000", 抓包)` 输出 492 字符，与 oracle 逐字节一致，且解出新第 2 段 1797329600000。
- 6 条任意明文 `encode_ibex` 向量逐字节一致（覆盖 AD/DA/AA/DD）；全部 `decode_ibex` 往返一致；3 条 `getibex_byibex` 向量一致。
- `tests/test_login_strict.py`：**54 passed**。
- 真实 `ptlogin checkstatus`：先用 `getibex_byibex` 把抓包 ibex 从 480 更新为 492 后发请求，HTTP 200、`code=0`（data 含 appId/areaId/ywGuid 等）。
- 未完成：从设备信息重建整段 ibex 的 `getibex` / Sora 设备指纹生成；任务路径不依赖它。

---

## 十六、2026-12-15 本地验证码 sidecar 集成

- 生产 `qdjob-tcap-shim:1.0`（源码已收入 `captcha_sidecar/`）与 `qdjob` 共享 netns，只监听 `127.0.0.1:443`；生产 compose 曾用 `旧版客户端的兼容域名在本机映射至回环地址` 接住上游镜像的旧域名请求。
- 它本地实现 `/gettxcollect`（点选）、`/gettxcollectslider`（滑块）、`/gettxpower`（PoW）：TDC 用 Node/jsdom，PoW 用本地 MD5 暴力，滑块用 OpenCV；点选点位识别调用 WebUI「验证码设置」里配置的 OpenAI 兼容视觉接口（也可用 `TCAP_VISION_*` 环境变量兜底）。
- `QDjob/Captcha.py`：三个端点改为 `QDJOB_TCAP_BASE`（默认 `https://127.0.0.1`）；`tokenid` 保留参数但可为空；`QDjob.py` 去掉两个「未设置 tokenid 就跳过」的门槛。
- `check_user_status` 改为请求 `/healthz`；WebUI/桌面/文档移除 tokenid 输入与购买链接，改用「检测验证码服务」。
- 生产日志：2026-12-14 与 12-15 08:23 的滑块请求成功（`/gettxcollectslider` + `/gettxpower`），点选有一次 `点位数量不符 (2 != 3)` 失败。
- 视觉 API 配置在 WebUI「验证码设置」：`config.json` 的 `captcha_service`（base/model/timeout/key，key 不回显）；sidecar 只读挂载 `data/config.json` 并按请求读取；源码/文档不再含自有 endpoint 或模型名。
- 验证：`tests/test_local_captcha.py` + 登录/管理测试（全部模拟网络，78 passed）；用仓库 `captcha_sidecar/` 重建 `qdjob-tcap-shim:repo-test`（Python 3.13）后，`/healthz` 200、`/gettxpower` 对 `md5("test0")` 返回 `pow_answer=test0`（calc 497ms）；挂载测试 config 后 `load_vision_settings` 与 `ask_vision` 使用 UI 配置。
