# 起点读书独立公开项目对照

核对日期为 2026 年 12 月 13 日。**在下列 10 个独立样本中，未找到可在 Linux Docker 容器里单独承担 QDjob 真实读者任务的公开执行器。** 最接近独立部署要求的是觅书，容器启动后提供书目发现服务。任务列表、进度条和完成提示还可能表示本地导入、写作目标或外部服务进度。判断能否替代时，先看谁执行任务，再看结果由谁确认。

| 要解决的问题 | 最有用的样本 | 已核实的边界 |
| --- | --- | --- |
| Linux 容器能否自行提供服务 | 觅书、novels | 觅书有镜像构建和健康检查，处理公开书目。novels 有 Linux 构建目标，处理章节更新通知。 |
| 数据源是否真的可用 | NovelFinder | 已收录 757 条公开书目的一份快照中，起点占 0 条，来源状态为受阻。 |
| 成功、停止和进度各指什么 | 网文资料导入、网文写作助手、点备 | 分别由桌面插件、本地字数统计、外部服务决定，三者的成功含义不同。 |
| 管理页或客户端能提供什么 | vue-qidian、react_qidian、FingerTip-20K、iOS-app-info | 支持管理界面设计、演示数据和人工交互设计，缺少真实读者任务的执行与确认依据。 |

**范围与方法。** 通过网页搜索发现项目，用 GitHub 仓库或仓库搜索接口核对，10 项的 `fork`（派生仓库标志）均为 `false`。排除 `JaniQuiz/QDjob`、迁移后的 `qdjob/QDjob` 及其派生网络、另行核对的同名项目和 `2061360308/QDjob-Daily`。该标志不能排除脱离网络的手动复制。标题中的仓库名链接到实时元数据，证据链接固定到当次核对的完整提交和行号。点备只列说明和状态测试的位置，不附工具地址。

“独立替代”要求公开源码能在 Linux 容器中执行目标读者任务，能区分完成、失败、需人工处理和结果未知，并能核对结果来源。依赖原发行版、非公开执行服务或人工操作客户端的方案不满足这一要求。只静态阅读公开资料，未运行第三方代码、构建镜像、连接项目服务或测试真实账号。以下是样本范围内的结论，不能证明全网不存在其他实现。

## 公开集成和部署

### 觅书 · [pipi242526/mishu](https://api.github.com/repos/pipi242526/mishu) `8eabc4ff8e43`

- [项目范围](https://github.com/pipi242526/mishu/blob/8eabc4ff8e43a764a9ac4818986573a221d745a5/README.md#L18-L22)和[月票榜解析结果](https://github.com/pipi242526/mishu/blob/8eabc4ff8e43a764a9ac4818986573a221d745a5/mishu/sources/qidian.py#L29-L43)对应书名、作者、链接、排名等书目字段。[服务端合并候选](https://github.com/pipi242526/mishu/blob/8eabc4ff8e43a764a9ac4818986573a221d745a5/server.py#L849-L858)把书库、榜单和分类结果合在一起。榜单名次无法证明某位读者执行过任务。
- [镜像构建文件](https://github.com/pipi242526/mishu/blob/8eabc4ff8e43a764a9ac4818986573a221d745a5/Dockerfile#L1-L27)采用 Alpine Linux 和 Python 3.12，以普通用户启动服务。[容器编排](https://github.com/pipi242526/mishu/blob/8eabc4ff8e43a764a9ac4818986573a221d745a5/compose.yml#L23-L35)挂载数据目录，默认只监听本机，根文件系统只读。[部署测试](https://github.com/pipi242526/mishu/blob/8eabc4ff8e43a764a9ac4818986573a221d745a5/tests/test_deployment.py#L9-L31)检查配置文本。本次未验证容器实际启动或当前页面可用性。
- [服务健康检查](https://github.com/pipi242526/mishu/blob/8eabc4ff8e43a764a9ac4818986573a221d745a5/server.py#L1680-L1682)只返回服务名、时间和正常标记。[来源检查](https://github.com/pipi242526/mishu/blob/8eabc4ff8e43a764a9ac4818986573a221d745a5/server.py#L664-L689)以候选数大于零判定成功，分别记上次尝试、上次成功及连续失败次数。[状态汇总](https://github.com/pipi242526/mishu/blob/8eabc4ff8e43a764a9ac4818986573a221d745a5/server.py#L715-L744)保留未知和检查中两种状态。可借鉴这套分层显示，避免用服务存活推断任务成功。

### 章节更新通知 · [chanyipiaomiao/novels](https://api.github.com/repos/chanyipiaomiao/novels) `3455882815a4`

[起点目录解析](https://github.com/chanyipiaomiao/novels/blob/3455882815a4dce06a9032b11d13f4fb19ce2e74/parser/table.go#L26-L45)只提取末章标题和链接。[定时检查](https://github.com/chanyipiaomiao/novels/blob/3455882815a4dce06a9032b11d13f4fb19ce2e74/engine/engine.go#L24-L75)比较前后章节，[写库和通知](https://github.com/chanyipiaomiao/novels/blob/3455882815a4dce06a9032b11d13f4fb19ce2e74/engine/engine.go#L78-L100)先保存变化再发送消息。由此可见，记录已更新时，通知仍可能失败。可将两种结果分开记录。[发行构建目标](https://github.com/chanyipiaomiao/novels/blob/3455882815a4dce06a9032b11d13f4fb19ce2e74/.goreleaser.yml#L7-L17)包含 Linux，不能据此认定有可用的容器部署。该提交来自 2018 年，目录结构的当前兼容性未经验证。

### 书源覆盖反例 · [Cfeat/NovelFinder](https://api.github.com/repos/Cfeat/NovelFinder) `33315638c2c1`

[作者公布的 2026-10-07 快照](https://github.com/Cfeat/NovelFinder/blob/33315638c2c17ec2572c3ccd7978e514a8cc37de/README.md#L65-L82)区分初始公开书目和人工补充。本次读取仓库内的静态数据，按平台复算，757 条公开书目中起点为 0 条。[起点来源记录](https://github.com/Cfeat/NovelFinder/blob/33315638c2c17ec2572c3ccd7978e514a8cc37de/data/public-catalog.json#L16123-L16129)标为 `blocked`（受阻），[总体覆盖](https://github.com/Cfeat/NovelFinder/blob/33315638c2c17ec2572c3ccd7978e514a8cc37de/data/public-catalog.json#L16138)为 `partial`（部分覆盖）。[仓库测试断言](https://github.com/Cfeat/NovelFinder/blob/33315638c2c17ec2572c3ccd7978e514a8cc37de/tests/catalog.test.mjs#L39-L48)也逐平台核对计数。这个历史样本说明界面有数据时，某一来源仍可能不可用。它不能说明起点今天是否可用。

## 任务状态和用户操作

### 网文资料导入 · [threeyang3/webnovel-import](https://api.github.com/repos/threeyang3/webnovel-import) `a27caffe6df0`

[插件清单](https://github.com/threeyang3/webnovel-import/blob/a27caffe6df0f0f1c9eb62f4bc47adbf3f64077f/manifest.json#L2-L8)标注 0.3.0，仅供桌面笔记软件 Obsidian 使用。[起点作品地址归一化](https://github.com/threeyang3/webnovel-import/blob/a27caffe6df0f0f1c9eb62f4bc47adbf3f64077f/src/adapters/qidian.ts#L17-L22)和[来源标识](https://github.com/threeyang3/webnovel-import/blob/a27caffe6df0f0f1c9eb62f4bc47adbf3f64077f/src/types.ts#L52)将同一平台的同一作品归为一项。

[批量处理](https://github.com/threeyang3/webnovel-import/blob/a27caffe6df0f0f1c9eb62f4bc47adbf3f64077f/src/ui.ts#L323-L353)有两个分支。独立保存模式写入笔记，另一分支只添加预览按钮，两者都会增加成功计数。[结束汇总](https://github.com/threeyang3/webnovel-import/blob/a27caffe6df0f0f1c9eb62f4bc47adbf3f64077f/src/ui.ts#L354-L368)分开列出失败、无效链接和未处理项，失败项可以单独打开。停止请求保留已完成的工作。建议报告明确区分“取得资料”“已保存”和“还需确认”，批次结束时列出尚未处理的数量。

### 网文写作助手 · [HatanoChihiro/obsidian-webnovel-assistant](https://api.github.com/repos/HatanoChihiro/obsidian-webnovel-assistant) `e05b1abd0a8a`

[插件清单](https://github.com/HatanoChihiro/obsidian-webnovel-assistant/blob/e05b1abd0a8a688581155eec1fb19f3178477832/manifest.json#L2-L9)为 4.3.1。[限时任务说明](https://github.com/HatanoChihiro/obsidian-webnovel-assistant/blob/e05b1abd0a8a688581155eec1fb19f3178477832/doc/USER_GUIDE.md#L898-L915)提到起点等平台的**作者**连载目标。[进度计算](https://github.com/HatanoChihiro/obsidian-webnovel-assistant/blob/e05b1abd0a8a688581155eec1fb19f3178477832/src/services/TaskManager.ts#L339-L350)取本地章节字数减去期初快照，最小为零。[到期结算](https://github.com/HatanoChihiro/obsidian-webnovel-assistant/blob/e05b1abd0a8a688581155eec1fb19f3178477832/src/services/TaskManager.ts#L384-L399)以目标字数判定字数任务达标与否。可借鉴按期保存基线、保留主动放弃记录。这个计算没有提供读者账号的任务回执。

### 点备 · 仅作边界对照

`qintaiyang/save_book`，提交 `99aa966d2ba3e9040755de2f38e6cc93b2fdcc6a`。项目说明 `README.md` 第 18–22、31、91–92、104–105、176 行说明客户端提交任务、刷新状态并等待服务端完成，关键处理实现未放入客户端仓库。该项目对第三方开放接口的声明，不能证明服务端可自行部署，也不能证明起点提供该接口。

只核对了上述说明与客户端状态测试 `test_backup_panel_polling.py` 第 33–51、65–84 行。测试要求切换到本地任务时停止服务端状态刷新，旧任务迟到的“已完成”响应不能覆盖当前任务。可将这两个场景用于报告页的离线回归。未运行测试或接入服务，不提供工具链接。

## 管理层、客户端界面和人工交互

### 管理端与阅读端分离 · [yaowuya/vue-qidian](https://api.github.com/repos/yaowuya/vue-qidian) `9868e25d2b54`

[模块说明](https://github.com/yaowuya/vue-qidian/blob/9868e25d2b54e8937eb6a2c1ca50ab9d60a21a3a/README.md#L1-L10)区分管理端、Node.js 后台与独立移动网页。管理端依赖后台，移动网页使用另一数据来源。[管理菜单](https://github.com/yaowuya/vue-qidian/blob/9868e25d2b54e8937eb6a2c1ca50ab9d60a21a3a/admin/src/router/index.js#L63-L83)管理分类和章节。[分页查询](https://github.com/yaowuya/vue-qidian/blob/9868e25d2b54e8937eb6a2c1ca50ab9d60a21a3a/admin/src/views/category/category.vue#L195-L219)在改变检索条件时先回第一页。可借鉴这种交互，管理页能查到记录也仅说明对应数据源可读。

### 仿起点读书界面 · [alltime1/react_qidian](https://api.github.com/repos/alltime1/react_qidian) `41481d0aafa5`

[主界面](https://github.com/alltime1/react_qidian/blob/41481d0aafa526e0310365756746371b7fd31496/src/App.tsx#L10-L55)列出四个导航项，在有效切换分支中只处理书架和精选。[示例书架数组](https://github.com/alltime1/react_qidian/blob/41481d0aafa526e0310365756746371b7fd31496/src/view/main/bookShelf/BookShelf.tsx#L11-L25)直接写在组件内，随后[传入展示组件](https://github.com/alltime1/react_qidian/blob/41481d0aafa526e0310365756746371b7fd31496/src/view/main/bookShelf/BookShelf.tsx#L166-L172)。适合验证模拟数据下的界面布局。页面截图或可点击的导航不足以证明已经连接真实任务。

### 安卓交互评测 · [tsinghua-fib-lab/FingerTip-20K](https://api.github.com/repos/tsinghua-fib-lab/FingerTip-20K) `e73a4dac3bd1`

[建议任务表第 646 行](https://github.com/tsinghua-fib-lab/FingerTip-20K/blob/e73a4dac3bd13ea32b7836525ff074a69cb047ea/test_suggestion.csv#L646)将 `com.qidian.QDReader`（起点读书安卓应用）与查看当前月票榜的用户意图对应。[评测说明](https://github.com/tsinghua-fib-lab/FingerTip-20K/blob/e73a4dac3bd13ea32b7836525ff074a69cb047ea/README.md#L43-L55)区分意图预测和依赖安卓设备的执行评测。可借鉴将“用户想做什么”和“是否收到结果”分栏显示。该样本只记录意图，无法证明执行完成。

### 手机应用启动信息 · [WengYuehTing/iOS-app-info](https://api.github.com/repos/WengYuehTing/iOS-app-info) `456dfae70a94`

[收集范围](https://github.com/WengYuehTing/iOS-app-info/blob/456dfae70a943db80fda91648c77036ea7deb768/README.md#L5-L8)限定为启动应用，[起点读书条目](https://github.com/WengYuehTing/iOS-app-info/blob/456dfae70a943db80fda91648c77036ea7deb768/README.md#L166)提供苹果手机应用的启动信息。该提交来自 2022 年，当前可用性未经验证。人工处理可以提示用户自行打开客户端核对，不能凭打开动作自动关闭待处理项。

## 对当前 QDjob 的建议

现有[独立报告](REPORTS.md#L7-L15)只展示脱敏记录和通知预览，[模拟执行器](EXECUTION.md#L1-L7)只演练虚构任务。保留两者分工，不建议据这些样本替换现网执行器。以下是依据当前工作区源码提出的离线验收用例，本次未执行。

| 优先核对 | 本地依据和建议验收结果 |
| --- | --- |
| 旧请求晚到 | [报告页查询](QDjob_editor/web_static/reports.js#L145-L167)在成功分支检查请求序号，异常分支直接改提示。模拟先发查询 A、后发查询 B，B 成功后 A 才失败。结果和提示都应保持 B 的状态。可补测旧错误覆盖新提示的情况。 |
| 来源失效与任务未知 | [执行快照](QDjob_editor/runtime/execution_status.py#L31-L65)和[现有过期用例](tests/test_report_web.py#L64-L90)区分心跳过期与文件不可读。保持历史可查，过期后隐藏旧进程状态。即使进程退出码为零，缺少任务结果时也应按[批次判定](QDjob_editor/runtime/run_reports.py#L34-L49)显示“信息不足”。 |
| 任务记录与通知分开 | [通知登记逻辑](QDjob_editor/runtime/run_history.py#L292-L314)先登记再调用发送函数，只读模式仅预览。用虚构批次模拟发送失败，确认原任务结果不变，失败不计为已送达，刷新报告不触发重发。 |

如果将来出现新候选，优先核对公开的执行入口、运行依赖和可追溯的单项结果。只具备界面、定时器或容器启动文件，仍无法判断是否执行过目标读者任务。
