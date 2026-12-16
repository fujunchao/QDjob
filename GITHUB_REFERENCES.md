# QDjob 补充调研 · 起点任务判断与自托管实现

2026-12-13 · 静态核对 GitHub 公开源码、测试、许可文件及本地工作区。未运行第三方代码或测试，未连接起点服务。外部测试仅做静态分析。下文注明已在 QDjob 验证的用例，其余为建议。

**优先看两个项目。** `tedburner/mario` 给出了福利任务漏判的具体案例和测试，适合校正「没看到任务就算完成」的判断。`qs-toolkit/qingqi-tools` 保留了同一个起点工具在不同目录中的版本记录，适合检验 7B 的版本选择与覆盖规则。两者均未确认仓库级复用许可，只借鉴判断方法和测试场景。

本轮补充核对 **8 个起点样本和 4 个自托管工程参考**，其中两项历史样本单列在末节。用户指定的 [QDReader 专项核对](CORE_RESEARCH.md#用户指定的-yuheng0101x--qdreader)另列。在这些公开证据中，未找到能在独立 Linux 环境下覆盖[本地十类任务及其触发条件](QDjob/task_processor.py#L133-L145)的完整实现。手机界面状态只能说明脚本看到了什么，不能证明奖励到账，也不能证明脚本仍适配当前客户端。

## 一、直接涉及起点读书的六个样本

### 1. tedburner/mario · 有证据才确认任务完成

[固定提交 a8bac6a8945d87bc7ac0258125f2ce7da727ded3](https://github.com/tedburner/mario/tree/a8bac6a8945d87bc7ac0258125f2ce7da727ded3) · 2026-12-03。该提交的文件树未见独立许可文件。依赖 Android 设备、起点客户端、无障碍服务和 ML Kit 中文文字识别，最低安卓接口级别 26，构建使用 Java 17。见[目标任务](https://github.com/tedburner/mario/blob/a8bac6a8945d87bc7ac0258125f2ce7da727ded3/README.md#L48-L51)、[运行方式](https://github.com/tedburner/mario/blob/a8bac6a8945d87bc7ac0258125f2ce7da727ded3/README.md#L81-L83)和[构建依赖](https://github.com/tedburner/mario/blob/a8bac6a8945d87bc7ac0258125f2ce7da727ded3/app/build.gradle#L5-L20)。

- [作者记录的漏判](https://github.com/tedburner/mario/blob/a8bac6a8945d87bc7ac0258125f2ce7da727ded3/README.md#L163)源于里程碑整行滚出屏幕，其他行显示已领取。修订后的定位器要求[没有待完成提示且能识别标题](https://github.com/tedburner/mario/blob/a8bac6a8945d87bc7ac0258125f2ce7da727ded3/app/src/main/java/com/mario/assistant/domain/welfare/WelfareTaskLocator.java#L206-L215)，[标题必须唯一](https://github.com/tedburner/mario/blob/a8bac6a8945d87bc7ac0258125f2ce7da727ded3/app/src/main/java/com/mario/assistant/domain/welfare/WelfareTaskLocator.java#L266-L275)。[执行器限制追加核对次数为三次](https://github.com/tedburner/mario/blob/a8bac6a8945d87bc7ac0258125f2ce7da727ded3/app/src/main/java/com/mario/assistant/application/welfare/WelfareTaskRunner.java#L60-L70)，[仍看不到时单列未确认](https://github.com/tedburner/mario/blob/a8bac6a8945d87bc7ac0258125f2ce7da727ded3/app/src/main/java/com/mario/assistant/application/welfare/WelfareTaskRunner.java#L554-L582)。如果只漏识别了待完成的副标题，仍可能误判。
- [任务预算](https://github.com/tedburner/mario/blob/a8bac6a8945d87bc7ac0258125f2ce7da727ded3/app/src/main/java/com/mario/assistant/domain/welfare/TaskEntryBudget.java#L35-L70)按任务名分别统计总进入次数和连续无进展次数，发生进展只重置后者。这里的进展只表示到达下一页面。可复用的是两种停止条件，预算耗尽本身不说明领取结果。
- 最值得移植到本地测试的是[可领取、已领取、别行已领取](https://github.com/tedburner/mario/blob/a8bac6a8945d87bc7ac0258125f2ce7da727ded3/app/src/test/java/com/mario/assistant/WelfareTaskLocatorTest.java#L186-L201)、[空帧与残缺行](https://github.com/tedburner/mario/blob/a8bac6a8945d87bc7ac0258125f2ce7da727ded3/app/src/test/java/com/mario/assistant/WelfareTaskLocatorTest.java#L291-L303)以及[累计任务各自停滞](https://github.com/tedburner/mario/blob/a8bac6a8945d87bc7ac0258125f2ce7da727ded3/app/src/test/java/com/mario/assistant/TaskEntryBudgetTest.java#L34-L68)。在 QDjob 中对应空列表、部分完成、相邻任务结果混入和连续无进展，无需引入安卓识别组件。

### 2. qs-toolkit/qingqi-tools · 同一工具的目录、版本和兼容条件

[固定提交 4c6f7f8960000f5e140d2921aa51ee44ebcaf1b6](https://github.com/qs-toolkit/qingqi-tools/tree/4c6f7f8960000f5e140d2921aa51ee44ebcaf1b6) · 2026-12-08。未确认仓库级开源许可证。[轻启宿主说明](https://github.com/thx853068675-dev/quietstart/blob/23903912ba221b7a25a74438af63f2ed2d6fcf89/README.md#L1-L4)将其定位为 HarmonyOS（鸿蒙系统）原生应用。工具包还要求相应的宿主版本、系统能力和目标应用。下表的接口级别不能直接套用至安卓安装包。[工具包内的作者归属说明](https://github.com/qs-toolkit/qingqi-tools/blob/4c6f7f8960000f5e140d2921aa51ee44ebcaf1b6/collections/composite/packs/quietstart.qidian-welfare-center/11.json#L1)不足以确认通用代码授权。

| 同一工具 `quietstart.qidian-welfare-center` | 固定提交中的记录 | 对选版的含义 |
| --- | --- | --- |
| [根目录旧索引](https://github.com/qs-toolkit/qingqi-tools/blob/4c6f7f8960000f5e140d2921aa51ee44ebcaf1b6/index.json#L38-L41) | 第 10 版 | 旧入口仍有自己的版本 |
| [现行综合目录](https://github.com/qs-toolkit/qingqi-tools/blob/4c6f7f8960000f5e140d2921aa51ee44ebcaf1b6/collections/composite/index.json#L284-L303) | 第 11 版，最低宿主版本编号 129261，平台接口级别至少 26，另列能力要求 | 129261 表示轻启宿主的版本编号 |
| [历史目录起始项](https://github.com/qs-toolkit/qingqi-tools/blob/4c6f7f8960000f5e140d2921aa51ee44ebcaf1b6/collections/composite/index-legacy.json#L821-L844)及[第 34 版](https://github.com/qs-toolkit/qingqi-tools/blob/4c6f7f8960000f5e140d2921aa51ee44ebcaf1b6/collections/composite/index-legacy.json#L1027-L1030) | 能查到第 21、34 版 | 跨目录取最大数字会把历史条目误选成现行条目 |

[目录说明](https://github.com/qs-toolkit/qingqi-tools/blob/4c6f7f8960000f5e140d2921aa51ee44ebcaf1b6/collections/composite/README.md#L9-L21)和[渠道升级说明](https://github.com/qs-toolkit/qingqi-tools/blob/4c6f7f8960000f5e140d2921aa51ee44ebcaf1b6/docs/source-channel-upgrades.md#L3-L5)区分了来源与宿主能力。[校验器](https://github.com/qs-toolkit/qingqi-tools/blob/4c6f7f8960000f5e140d2921aa51ee44ebcaf1b6/tools/composite.cjs#L8-L19)拦截重复包名及包内重复版本。[版本测试](https://github.com/qs-toolkit/qingqi-tools/blob/4c6f7f8960000f5e140d2921aa51ee44ebcaf1b6/tests/composite-versions.test.cjs#L8-L28)先按宿主区间过滤，再取兼容版本中的最大值。该测试使用其他包，仅证明选版规则的示例，不能充当起点专项测试。

旧版任务定义把「已领取」分别绑定到[激励任务](https://github.com/qs-toolkit/qingqi-tools/blob/4c6f7f8960000f5e140d2921aa51ee44ebcaf1b6/packs/quietstart.qidian-welfare-center/10.json#L95-L103)与[三次广告里程碑](https://github.com/qs-toolkit/qingqi-tools/blob/4c6f7f8960000f5e140d2921aa51ee44ebcaf1b6/packs/quietstart.qidian-welfare-center/10.json#L422-L430)。[第 10 版目标包名](https://github.com/qs-toolkit/qingqi-tools/blob/4c6f7f8960000f5e140d2921aa51ee44ebcaf1b6/packs/quietstart.qidian-welfare-center/10.json#L80-L82)与本地 `QDjob/QDjob.py` 第 436 行标识不同，不能据此推断兼容。对 7B，建议保留显式版本关联和来源，避免混用工具包版号、宿主版号和起点软件版号。

### 3. dammu/QidianAutoJs · 分清未满足条件与无法判断

[固定提交 e946aff037f23cc4bcef3198fc18ea3b9b235d55](https://github.com/dammu/QidianAutoJs/tree/e946aff037f23cc4bcef3198fc18ea3b9b235d55) · 2025-03-15。未见独立许可文件。[说明](https://github.com/dammu/QidianAutoJs/blob/e946aff037f23cc4bcef3198fc18ea3b9b235d55/README.md#L1-L9)要求安卓起点及 AutoJS Modify 脚本环境，作者建议配合 Shizuku。

[签到判断](https://github.com/dammu/QidianAutoJs/blob/e946aff037f23cc4bcef3198fc18ea3b9b235d55/main.js#L115-L137)能区分已签到、尚未签到和状态不明，但[主入口已注释这段调用](https://github.com/dammu/QidianAutoJs/blob/e946aff037f23cc4bcef3198fc18ea3b9b235d55/main.js#L191-L202)。实际存在的是[按开关调用连签礼包](https://github.com/dammu/QidianAutoJs/blob/e946aff037f23cc4bcef3198fc18ea3b9b235d55/main.js#L207-L218)。[礼包天数判断](https://github.com/dammu/QidianAutoJs/blob/e946aff037f23cc4bcef3198fc18ea3b9b235d55/Tasks/claimContinuousCheckInGift.js#L37-L67)把读取失败和不符合条件都归成同一个否定结果，[点击成功就返回成功](https://github.com/dammu/QidianAutoJs/blob/e946aff037f23cc4bcef3198fc18ea3b9b235d55/Tasks/claimContinuousCheckInGift.js#L175-L183)。可据此补测「条件不符」「读不到条件」「发起后未确认」三个分支。其[固定兑换档位](https://github.com/dammu/QidianAutoJs/blob/e946aff037f23cc4bcef3198fc18ea3b9b235d55/main.js#L507-L530)不宜移植，本地已按[实际商品价格和余额择优](QDjob/QDjob.py#L2156-L2171)。

### 4. gofreeing/qidian-hamibot · 说明、历史实现和当前调用分开看

[核对提交 8563cd1c2e6a67e7a757e0e9e967a825704fb87d](https://github.com/gofreeing/qidian-hamibot/tree/8563cd1c2e6a67e7a757e0e9e967a825704fb87d) · 2026-03-22。[历史提交 b12fb6eb0c1db161a5f71987ab0cebf85dc18347](https://github.com/gofreeing/qidian-hamibot/tree/b12fb6eb0c1db161a5f71987ab0cebf85dc18347) · 2025-06-19。两份文件树均未见独立许可证。[当前说明](https://github.com/gofreeing/qidian-hamibot/blob/8563cd1c2e6a67e7a757e0e9e967a825704fb87d/README.md#L1-L16)列出签到、抽奖、兑换、游戏和碎片，依赖 Hamibot、亮屏未锁定的手机及起点客户端。

[核对版本的循环](https://github.com/gofreeing/qidian-hamibot/blob/8563cd1c2e6a67e7a757e0e9e967a825704fb87d/qidian.js#L545-L551)按[同一行的状态和类别跳过已领取、充值等项目](https://github.com/gofreeing/qidian-hamibot/blob/8563cd1c2e6a67e7a757e0e9e967a825704fb87d/qidian.js#L564-L588)，[搜索耗尽后统一输出完成](https://github.com/gofreeing/qidian-hamibot/blob/8563cd1c2e6a67e7a757e0e9e967a825704fb87d/qidian.js#L593-L602)。这种汇总不能证明每项有回执。历史版本能追到[分项调用](https://github.com/gofreeing/qidian-hamibot/blob/b12fb6eb0c1db161a5f71987ab0cebf85dc18347/qidian.js#L997-L1010)、[抽奖机会为零](https://github.com/gofreeing/qidian-hamibot/blob/b12fb6eb0c1db161a5f71987ab0cebf85dc18347/qidian.js#L312-L325)、[周日分支及实际兑换语句](https://github.com/gofreeing/qidian-hamibot/blob/b12fb6eb0c1db161a5f71987ab0cebf85dc18347/qidian.js#L379-L404)和[碎片余量判断](https://github.com/gofreeing/qidian-hamibot/blob/b12fb6eb0c1db161a5f71987ab0cebf85dc18347/qidian.js#L459-L463)。可借鉴按任务记录「机会已用尽」，历史调用仅用于说明当时的行为。

### 5. CrazyCxl/AutoWater · 有明确许可的有限循环反例

[固定提交 a0ae447693df8e75d691b1c0299641de690384f8](https://github.com/CrazyCxl/AutoWater/tree/a0ae447693df8e75d691b1c0299641de690384f8) · 2025-10-10 · [MIT 许可证](https://github.com/CrazyCxl/AutoWater/blob/a0ae447693df8e75d691b1c0299641de690384f8/LICENSE#L1-L13)。依赖 [AutoJs 安卓脚本环境](https://github.com/CrazyCxl/AutoWater/blob/a0ae447693df8e75d691b1c0299641de690384f8/README.md#L1-L7)及起点应用。[入口](https://github.com/CrazyCxl/AutoWater/blob/a0ae447693df8e75d691b1c0299641de690384f8/main.js#L8-L14)确实调用起点模块。[定位逻辑](https://github.com/CrazyCxl/AutoWater/blob/a0ae447693df8e75d691b1c0299641de690384f8/app/qidian.js#L6-L25)取激励任务的相邻节点，[循环](https://github.com/CrazyCxl/AutoWater/blob/a0ae447693df8e75d691b1c0299641de690384f8/app/qidian.js#L28-L48)看到已领取或达到十次就退出，没有分别返回两个结果。可借鉴上限控制，需额外区分已确认、次数耗尽和目标缺失。

### 6. LuciferThunder/qidian-sign · 通知不应反向触发业务

[固定提交 debc8d6e02513ee3d69e9455699b4631bb9c6285](https://github.com/LuciferThunder/qidian-sign/tree/debc8d6e02513ee3d69e9455699b4631bb9c6285) · 2025-09-03。[作者声明 MIT](https://github.com/LuciferThunder/qidian-sign/blob/debc8d6e02513ee3d69e9455699b4631bb9c6285/README.md#L347-L349)，该提交未见独立许可正文，复用前需核清授权。[项目说明](https://github.com/LuciferThunder/qidian-sign/blob/debc8d6e02513ee3d69e9455699b4631bb9c6285/README.md#L72)及[运行要求](https://github.com/LuciferThunder/qidian-sign/blob/debc8d6e02513ee3d69e9455699b4631bb9c6285/README.md#L124-L129)显示容器部署仍需 Python、Appium、安卓真机或模拟器及起点应用。

[调用入口](https://github.com/LuciferThunder/qidian-sign/blob/debc8d6e02513ee3d69e9455699b4631bb9c6285/qidianAutoSign.py#L108-L113)把收件人交给发送函数。[收件人循环](https://github.com/LuciferThunder/qidian-sign/blob/debc8d6e02513ee3d69e9455699b4631bb9c6285/qidianAutoSign.py#L98-L104)在没有预设消息时会调用签到逻辑，多个收件人可能导致重复调用。QDjob 应保持执行与投递分离，让各收件人读取同一次执行的固定结果。这里的证据只涉及调用关系。

## 二、四个有明确许可证的自托管工程参考

下列项目各自解决一个具体问题。建议先复用规则和测试情景，不给 7B 添加服务依赖。

### jupyter-server/jupyter_server · 只保存用户改动

[固定提交 cb852587633d5539e753ce9aa1e86e055e4f50bb](https://github.com/jupyter-server/jupyter_server/tree/cb852587633d5539e753ce9aa1e86e055e4f50bb) · 2026-12-09 · [BSD 三条款](https://github.com/jupyter-server/jupyter_server/blob/cb852587633d5539e753ce9aa1e86e055e4f50bb/LICENSE#L1-L20)。完整服务需 [Python 3.10 及以上和服务端依赖](https://github.com/jupyter-server/jupyter_server/blob/cb852587633d5539e753ce9aa1e86e055e4f50bb/pyproject.toml#L24-L45)。

[配置服务](https://github.com/jupyter-server/jupyter_server/blob/cb852587633d5539e753ce9aa1e86e055e4f50bb/jupyter_server/services/config/manager.py#L24-L39)逆序合并多个目录，只向用户目录写入。启用分目录读取时，[写入前剔除默认值](https://github.com/jupyter-server/jupyter_server/blob/cb852587633d5539e753ce9aa1e86e055e4f50bb/jupyter_server/config_manager.py#L113-L138)，[测试核对落盘内容](https://github.com/jupyter-server/jupyter_server/blob/cb852587633d5539e753ce9aa1e86e055e4f50bb/tests/test_config_manager.py#L32-L50)。适合检查本地保存档案后是否意外复制整份内置表。其[遇到损坏的 JSON 文件时跳过](https://github.com/jupyter-server/jupyter_server/blob/cb852587633d5539e753ce9aa1e86e055e4f50bb/jupyter_server/config_manager.py#L80-L110)的做法不宜沿用。显式覆盖即使暂时等于默认值，也可能表达固定版本的意图，不能静默删除。

### OctoPrint/OctoPrint · 同名覆盖与引用保护

[开发分支固定提交 b94300dbf94dc7efb0c39cda6910ef6f1559f097](https://github.com/OctoPrint/OctoPrint/tree/b94300dbf94dc7efb0c39cda6910ef6f1559f097) · 2026-12-10 · [AGPL 第 3 版](https://github.com/OctoPrint/OctoPrint/blob/b94300dbf94dc7efb0c39cda6910ef6f1559f097/LICENSE.txt#L1-L4)。完整程序需 [Python 3.11 及以上、低于 3.16，并需安装项目依赖](https://github.com/OctoPrint/OctoPrint/blob/b94300dbf94dc7efb0c39cda6910ef6f1559f097/pyproject.toml#L49-L86)。

[档案管理器](https://github.com/OctoPrint/OctoPrint/blob/b94300dbf94dc7efb0c39cda6910ef6f1559f097/src/octoprint/printer/profile.py#L364-L406)禁止删除当前及默认档案，更新当前项后重新选中。[保存逻辑](https://github.com/OctoPrint/OctoPrint/blob/b94300dbf94dc7efb0c39cda6910ef6f1559f097/src/octoprint/printer/profile.py#L533-L547)先校验，显式允许覆盖后才原子写入。可用于设计「新增遇重名」「编辑已有项」「重命名冲突」的不同反馈。[加载时可能迁移并回写](https://github.com/OctoPrint/OctoPrint/blob/b94300dbf94dc7efb0c39cda6910ef6f1559f097/src/octoprint/printer/profile.py#L507-L530)，本地列出档案应继续保持只读。当前 7B 没有默认或活动档案的要求，无须照搬打印机的选择状态。

### healthchecks/healthchecks · 交错与重复的结束证据

[固定提交 e668112d968ab10a3c53a79d5bf87fd1b9fe1c05](https://github.com/healthchecks/healthchecks/tree/e668112d968ab10a3c53a79d5bf87fd1b9fe1c05) · 2026-12-11 · [BSD 三条款](https://github.com/healthchecks/healthchecks/blob/e668112d968ab10a3c53a79d5bf87fd1b9fe1c05/LICENSE#L1-L10)。自托管需 [Python 3.12 及以上、Django 6.1 和数据库](https://github.com/healthchecks/healthchecks/blob/e668112d968ab10a3c53a79d5bf87fd1b9fe1c05/README.md#L14-L20)，[默认可用 SQLite](https://github.com/healthchecks/healthchecks/blob/e668112d968ab10a3c53a79d5bf87fd1b9fe1c05/README.md#L120-L121)，告警还需[常驻后台进程](https://github.com/healthchecks/healthchecks/blob/e668112d968ab10a3c53a79d5bf87fd1b9fe1c05/README.md#L222-L234)。

[宽限窗口](https://github.com/healthchecks/healthchecks/blob/e668112d968ab10a3c53a79d5bf87fd1b9fe1c05/hc/api/models.py#L355-L378)用于识别迟到信号。[历史耗时配对](https://github.com/healthchecks/healthchecks/blob/e668112d968ab10a3c53a79d5bf87fd1b9fe1c05/hc/api/models.py#L815-L826)只回溯同一执行编号，遇到前一条同编号终态即停止。[交错编号](https://github.com/healthchecks/healthchecks/blob/e668112d968ab10a3c53a79d5bf87fd1b9fe1c05/hc/api/tests/test_ping_model.py#L46-L53)和[连续两次成功](https://github.com/healthchecks/healthchecks/blob/e668112d968ab10a3c53a79d5bf87fd1b9fe1c05/hc/api/tests/test_ping_model.py#L62-L68)是可移植用例。其[实时状态更新](https://github.com/healthchecks/healthchecks/blob/e668112d968ab10a3c53a79d5bf87fd1b9fe1c05/hc/api/models.py#L503-L539)在失败或无编号成功时也可能清除运行标记。该服务监测外部回执，无法证明 QDjob 子进程已经退出，不能以此解除本地互斥。

### prometheus/alertmanager · 去重范围与投递结果

[固定提交 e8a62d4ce977e215a7a27d989b0d8fa1fdc7d4b3](https://github.com/prometheus/alertmanager/tree/e8a62d4ce977e215a7a27d989b0d8fa1fdc7d4b3) · 2026-12-12 · [Apache 2.0](https://github.com/prometheus/alertmanager/blob/e8a62d4ce977e215a7a27d989b0d8fa1fdc7d4b3/LICENSE#L1-L3)。可用[独立二进制或 Docker，源码构建另需 Go 和 Node.js](https://github.com/prometheus/alertmanager/blob/e8a62d4ce977e215a7a27d989b0d8fa1fdc7d4b3/README.md#L14-L33)，实际投递需[配置路由与接收方](https://github.com/prometheus/alertmanager/blob/e8a62d4ce977e215a7a27d989b0d8fa1fdc7d4b3/README.md#L52-L66)。

[接收方处理链](https://github.com/prometheus/alertmanager/blob/e8a62d4ce977e215a7a27d989b0d8fa1fdc7d4b3/notify/notify.go#L241-L263)区分接收组、渠道和序号，依次去重、尝试发送、记录结果。[查找通知记录](https://github.com/prometheus/alertmanager/blob/e8a62d4ce977e215a7a27d989b0d8fa1fdc7d4b3/notify/dedup_stage.go#L117-L157)与[比较事件集合](https://github.com/prometheus/alertmanager/blob/e8a62d4ce977e215a7a27d989b0d8fa1fdc7d4b3/notify/dedup_stage.go#L50-L94)可以分辨同组新增异常和纯重复，[后续登记](https://github.com/prometheus/alertmanager/blob/e8a62d4ce977e215a7a27d989b0d8fa1fdc7d4b3/notify/set_notifies_stage.go#L62-L93)保留分组和状态集合。[重复间隔测试](https://github.com/prometheus/alertmanager/blob/e8a62d4ce977e215a7a27d989b0d8fa1fdc7d4b3/notify/notify_test.go#L139-L155)明确允许到期重发。QDjob 可参考接收方维度，保持现有不自动重发的约束。

## 三、与本地工作区的差异和建议用例

本地基线为 `957fa21e0870997bb48b7bb4f3b8115a4980f75a` 加 2026-12-13 工作区未提交改动。以下本地链接指向这次读取的文件，当前提交本身不包含全部 7B 实现。[报告端说明](REPORTS.md#L3-L13)明确原版仍负责生产调度，网页只提供脱敏报告和通知预览。

### 7B 已覆盖内置表升级场景

- **已有能力。** [版本读取与校验](QDjob_editor/core/profiles.py#L59-L96)拒绝损坏、重复的记录。[目录和写入保护](QDjob_editor/core/profiles.py#L99-L119)用跨文件共享锁及单文件原子替换。[版本合并与删除](QDjob_editor/core/profiles.py#L121-L155)按版本号和版本编号联合定位，标注内置、本地、覆盖三种来源，删除覆盖项会回退到内置值，被引用的纯本地版本不可删。[档案更新](QDjob_editor/core/profiles.py#L157-L186)省略字段保留原值，显式指定解除版本关联才解绑。已有[独立命令行](QDjob_editor/manage_profiles.py#L10-L48)、[无网络独立数据目录](compose.profiles.yml#L8-L19)、[引用及覆盖测试](tests/test_profiles.py#L14-L65)和[写入失败保护测试](tests/test_profiles.py#L153-L190)。
- **已验证。** [换镜像模拟](tests/test_profiles.py#L243)在临时副本中让内置表新增更高版本，并更新同一联合键的 SDK 值。即使本地显式覆盖恰好等于旧默认值，升级后也保持用户设定，删除覆盖后回到新默认值。若内置项消失，同一覆盖变为本地版本，档案引用保持不变。[引用保护](tests/test_profiles.py#L43)另行验证纯本地版本被引用时拒删。
- **后续范围。** 若要提示默认值已变，需要保存旧基线或同时提供两份表。当前来源标记只能说明本次合并结果。当前同名保存会更新已有档案，未提供改名操作。

### 再补任务判断，保留报告端的证据边界

[签到业务](QDjob/QDjob.py#L1071-L1075)和[报告分类](QDjob_editor/runtime/run_reports.py#L34-L45)已经区分「今日已签到」「本次签到成功」。[归并逻辑](QDjob_editor/runtime/run_reports.py#L98-L157)按批内用户序号和任务名去重，冲突影响批次结论。[现有测试](tests/test_run_reports.py#L20-L68)覆盖冲突与精确匹配。[相邻任务及跨用户用例](tests/test_run_reports.py#L70)已验证甲缺失的签到终态不会被其他任务的已领取提示或乙的已签到结果填补。去重只保证重复证据不重复计数，无法证明上游只执行了一次。

| 业务分支 | 本地已核实行为 | 建议增加的固定输入及预期 |
| --- | --- | --- |
| [广告加点](QDjob/QDjob.py#L1354-L1369) | 空列表与全部完成共用成功路径，尚未解锁也可能返回成功 | 分别输入缺失、空、全完成、部分锁定。没有明确业务约定时把空结果保留为未确认，锁定单列原因 |
| [激励碎片前置判断](QDjob/QDjob.py#L1697-L1703)与[复核](QDjob/QDjob.py#L1732-L1740) | 前者只看末项，后者检查全体。空列表对两种判断的影响不同 | 调换一项已完成、一项待办的次序，结果应一致。空列表不能靠全称判断自动变成完成 |
| [游戏中心](QDjob/QDjob.py#L1849-L1859)与[每日抽奖](QDjob/QDjob.py#L2041-L2043) | 游戏区分已领取和完成待领，抽奖机会耗尽仍返回通用完成 | 分别核对已领、待领、本次领取确认、无机会。没有明确终态时保留通用结果，不推断新增奖励 |

[业务执行器](QDjob/task_processor.py#L55-L62)把成功消息写入统一终态。若要细分，应先由产生结果的一侧给出稳定、可验证的分类，报告端仅接受完整匹配的已知分类。原始响应、任意文本和点击次数均不作为到账证据。

### 通知去重与执行监督各补一组故障用例

1. **通知。** [通知表](QDjob_editor/runtime/run_history.py#L144)按批次编号唯一登记。[投递逻辑](QDjob_editor/runtime/run_history.py#L292-L326)先登记再发送，失败或中断后不自动重发。[已有测试](tests/test_run_history.py#L68-L103)覆盖重复和失败。同一批晚到的新异常会被先前登记挡住。建议以模拟发送函数分别检验重复采集、同批新增异常、登记后中断、发送后未写回。中断后保留「结果未知」，不能声称已送达。若将来要求多渠道独立投递，再把接收方和渠道加入去重键，明确新增异常是否只更新预览。全程不重新执行业务。
2. **监督。** [执行表](QDjob_editor/runtime/execution.py#L40-L85)已有分钟唯一约束，[启动检查](QDjob_editor/runtime/execution.py#L140-L173)持有进程锁并检查在途记录，[结束回写](QDjob_editor/runtime/execution.py#L207-L229)使用同一执行编号。[历史采集](QDjob_editor/runtime/run_history.py#L86-L119)核对首尾编号，并[防止短副本覆盖较完整记录](QDjob_editor/runtime/run_history.py#L167-L205)。[现有用例](tests/test_execution.py#L201-L252)覆盖监督进程丢失。建议用合成记录模拟 A 开始、B 开始、A 迟到结束、A 重复结束，要求 B 不被关闭、A 不重复计数。再输入错误编号和冲突退出码，无法核实时保持未知，不自动补跑。[单向状态快照](QDjob_editor/runtime/execution_status.py#L8-L19)不含批次编号，[满 30 秒后过期](QDjob_editor/runtime/execution_status.py#L43-L63)，不能作为解除在途记录的证据。

## 四、另两个起点历史样本

| 项目与许可 | 本次核对深度 | 证据限度 |
| --- | --- | --- |
| [Wenmoux/checkbox · f7d0b2201bd911cf3425e13a883fd9fc70890f9b](https://github.com/Wenmoux/checkbox/tree/f7d0b2201bd911cf3425e13a883fd9fc70890f9b) · [MIT](https://github.com/Wenmoux/checkbox/blob/f7d0b2201bd911cf3425e13a883fd9fc70890f9b/LICENSE#L1-L13) | [说明第 85 行](https://github.com/Wenmoux/checkbox/blob/f7d0b2201bd911cf3425e13a883fd9fc70890f9b/README.md#L85)列起点签到、投推荐票和角色比心。[变更记录](https://github.com/Wenmoux/checkbox/blob/f7d0b2201bd911cf3425e13a883fd9fc70890f9b/README.md#L208-L211)提及每日抽卡。[项目清单](https://github.com/Wenmoux/checkbox/blob/f7d0b2201bd911cf3425e13a883fd9fc70890f9b/package.json#L7-L8)标明 Node.js 入口，[许可字段](https://github.com/Wenmoux/checkbox/blob/f7d0b2201bd911cf3425e13a883fd9fc70890f9b/package.json#L18)与正文一致 | [起点模块](https://github.com/Wenmoux/checkbox/blob/f7d0b2201bd911cf3425e13a883fd9fc70890f9b/scripts/qidian.js#L70-L96)对签到和角色抽卡分别汇总。[该文件最后一次变更](https://github.com/Wenmoux/checkbox/commit/a6ddfde127f0bdc217f3e3e51ba370f6a33bd736)在 2022-04-19。每日抽卡无法证明支持本地福利中心抽奖，当前可用性未经验证 |
| [Ren-Boo/QiDianDuShu · f074b055f95c696625ba2db32735eda26b519fa7](https://github.com/Ren-Boo/QiDianDuShu/tree/f074b055f95c696625ba2db32735eda26b519fa7) · 未见明确许可证 | [安卓无障碍要求](https://github.com/Ren-Boo/QiDianDuShu/blob/f074b055f95c696625ba2db32735eda26b519fa7/起点读书脚本7.3.js#L7-L9)和 [Auto.js 主脚本](https://github.com/Ren-Boo/QiDianDuShu/blob/f074b055f95c696625ba2db32735eda26b519fa7/起点读书脚本7.3.js#L348-L350)可见碎片调用已注释。独立模块[计数从零开始](https://github.com/Ren-Boo/QiDianDuShu/blob/f074b055f95c696625ba2db32735eda26b519fa7/激励碎片.js#L73)，[先加一再检查成功提示](https://github.com/Ren-Boo/QiDianDuShu/blob/f074b055f95c696625ba2db32735eda26b519fa7/激励碎片.js#L132-L142)，[零次被解释为已达上限](https://github.com/Ren-Boo/QiDianDuShu/blob/f074b055f95c696625ba2db32735eda26b519fa7/激励碎片.js#L149-L153) | [签到分支](https://github.com/Ren-Boo/QiDianDuShu/blob/f074b055f95c696625ba2db32735eda26b519fa7/起点读书脚本7.3.js#L266-L273)也说明点击、找不到入口和明确回执应分开。尝试次数不能作为成功次数。[说明记录抽奖被停用](https://github.com/Ren-Boo/QiDianDuShu/blob/f074b055f95c696625ba2db32735eda26b519fa7/README.md#L4-L8)，[周日兑换由用户处理](https://github.com/Ren-Boo/QiDianDuShu/blob/f074b055f95c696625ba2db32735eda26b519fa7/README.md#L64-L65)，不能据此确认主流程支持这些任务 |
