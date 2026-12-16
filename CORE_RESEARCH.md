# QDjob 闭源依赖与公开实现对照

2026-12-13 · Linux Docker · 上游 [qdjob/QDjob `957fa21`](https://github.com/qdjob/QDjob/tree/957fa21e0870997bb48b7bb4f3b8115a4980f75a) · 对照发行版 `v1.4.5`

**[软件版本表和本地档案](PROFILES.md)已经可以独立维护。** 上游旧版公开过这部分代码。在本次核对的公开项目中，尚未找到能替代起点账号登录、底层通信和配套数据，并独立运行现有 10 类任务的完整实现。生产调度保留原状。其他项目按运行环境和可借鉴的功能列在[同类项目对照](RELATED_PROJECTS.md)中。

## 缺失文件分别影响什么

| 能力 | 本地证据 | 判断与可行的下一步 |
| --- | --- | --- |
| 版本表、本地档案 | [管理端调用处](QDjob_editor/webapp/web_editor.py#L912)和[版本表](QDjob_editor/versions.json) | 旧版公开过 `device_manager.py`。[独立实现](QDjob_editor/core/profiles.py)修正下述两项历史问题，只管理普通档案，不导入原版设备文件。 |
| 业务执行与编辑器通信 | [主程序](QDjob/QDjob.py#L10)和[编辑器工具](QDjob_editor/core/utils.py#L3)各自导入 `enctrypt_qidian.py` | 两处文件均缺失。只补管理端模块无法让主程序从源码启动。真实执行仍依赖发行程序。 |
| 起点账号登录 | [编辑器业务层](QDjob_editor/webapp/web_service.py#L20)导入 `core.Login` | [报告页认证](QDjob_editor/webapp/web_auth.py)只管理本系统访问。起点登录继续由原版承担，等待可用的授权接口或可构建源码。 |
| 配套数据 | [构建工具](QDjob_editor/gen_embedded.py#L25)将 `login_data.json` 作为输入 | 构建工具需要现成数据。公开的 `versions.json` 只记录软件版本，不能提供这个输入。 |

[上游说明](https://github.com/qdjob/QDjob/blob/957fa21e0870997bb48b7bb4f3b8115a4980f75a/README_zh.md#L70-L100)明确列出了不公开的模块和数据。它也列出了 `core/device_manager.py`，但在该提交的文件树中找不到此路径。没有证据可以判断删除旧文件的动机。

## 最有价值的源码来自 v1.4.4

[旧版文件](https://github.com/qdjob/QDjob/blob/a7243ebdd8f775efd252696e920271554692567e/QDjob_editor/device_manager.py#L64-L182)在 [v1.4.5 重构](https://github.com/qdjob/QDjob/commit/8623ab17565bae5fca6bb41e8c28fdf5559300f7)前仍然存在。`v1.4.4` 和重构前最后一次提交 `fe28a3a` 中的该文件内容相同，Git 文件对象为 `05fcbf246009c27a69363337a6ae6f2804907729`。两个版本的 `versions.json` 与当前版本也一致。

用 Python 语法树提取网页端对 `device_manager` 的直接调用，按参数个数和关键字与旧版定义逐项绑定。上游基线和本地工作区各有 **20 处调用、14 个函数名、0 处参数不匹配**。其中 9 处调用只涉及版本管理的 4 个函数。这个检查没有覆盖其他函数的返回值、数据格式和实际业务行为。

离线实验仅选取旧版中经过检查的版本表、空档案增删改查及其文件读写函数。工作目录指向临时目录，输入为内置版本表、合成版本与空档案。未导入完整旧编辑器，未使用真实账号。下表同时给出迁移后的验收用例。

| 用例 | 本次实验结果 | 迁移时的验收条件 |
| --- | --- | --- |
| 工作目录为空，读取内置表 | 6 条。读取没有创建文件 | 初次只读加载不依赖账号或网络 |
| 覆盖第一条的非主键字段，再追加一个新版本 | 7 条，原顺序保留。清空覆盖表后恢复 6 条 | 按版本名和版本编号联合去重，删除覆盖项后重新显示内置项 |
| 工作目录的版本文件仅含一个左花括号 | 仍能读出 6 条内置记录 | 保留原文件并提示格式异常，避免后续静默覆盖 |
| 内置表仍在编辑器根目录，将模块移到 `core/`，启动入口和工作目录都位于别处 | **读出 0 条**。[旧路径查找](https://github.com/qdjob/QDjob/blob/a7243ebdd8f775efd252696e920271554692567e/QDjob_editor/device_manager.py#L124-L136)没有覆盖这种布局 | 显式定位内置表，独立工作目录只存覆盖项。更换启动位置后仍读出 6 条 |
| 同名空档案先写备注 A，后写 B，重新从磁盘读取，再删除 | **两次均返回成功，重读仍为 A**。删除后为 0 条 | 在同一份列表上查找、修改并保存，重新打开后只有一行且备注为 B，其他档案保持不变 |

最后一个问题可以从[更新函数](https://github.com/qdjob/QDjob/blob/a7243ebdd8f775efd252696e920271554692567e/QDjob_editor/device_manager.py#L75-L111)解释。它先读取列表，再通过另一次读取取得同名记录，修改的是第二份对象，最终保存的是第一份列表。这个现象只在历史源码的离线实验中复现，当前生产二进制的表现未知。

### 已落地的部分和剩余依赖

1. [独立命令行](QDjob_editor/manage_profiles.py)单独打包，使用[断网容器及独立目录](compose.profiles.yml)。不调用[原版编辑器启动分支](QDjob_editor/webapp/web_editor.py#L277)，不增加报告网页权限。没有恢复设备解析、起点登录、私有通信或定时提交功能。
2. [回归测试](tests/test_profiles.py)和 Linux 容器验收已验证切换目录仍读取 6 条、同名档案重读为 B、版本关联不会被备注更新覆盖、删除本地覆盖恢复内置项。损坏文件、重复记录、写锁冲突与临时文件替换失败均保留原数据。独立档案用 `profiles.json`，旧版 `devices.json` 不参与读写。
3. 需要上游支持时，优先确认 `v1.4.5` 对应的设备管理源码、受支持的单次执行入口、独立工作目录、配置写回归属和结构化终态。确认接口覆盖范围后再验证真实任务。[交接条件](HANDOVER.md)继续适用。

## 已有同类读者任务的项目

以下两项来自首轮检索。本轮深入核对 QDReader，并新增[8 个起点相关样本与 4 个自托管工程参考](GITHUB_REFERENCES.md)，与此前[10 个管理与集成样本](RELATED_PROJECTS.md)分开统计。只读检查文件与版本历史，未运行第三方脚本。

| 项目证据 | 与现有任务的交集 | 可借鉴的做法和限制 |
| --- | --- | --- |
| [QDReader 任务表](https://github.com/Yuheng0101/X/blob/a9cd1900b97f7ed9e77114b63bb7b940a2594c05/Tasks/QDReader/README.md#L19-L30) | 签到、激励碎片、每日抽奖、每周兑换、章节卡查询有相似业务目标。 | 适合复核任务开关和签到结果的含义。维护者声明存在网关依赖，未找到可单独部署的配套实现。 |
| [Autoxjs-QidianFreeCenter 的运行环境说明](https://github.com/qkqpttgf/Autoxjs-QidianFreeCenter/blob/0ec066a49e277ec930e488552fb611a663e41884/README.md#L2-L18) | 以安卓客户端界面和文字识别处理福利中心任务。 | 可借鉴按客户端版本记录测试条件、明确转人工和汇总结果。作者列出的版本为 7.9.448 和 7.9.480，未覆盖本次提供的 7.9.420。依赖安卓界面，不能直接放入当前 Linux 执行容器。 |

### 用户指定的 Yuheng0101/X · QDReader

**最值得借鉴的是把签到结果、奖励领取、章节卡查询和通知送达分别确认。** [任务表](https://github.com/Yuheng0101/X/blob/a9cd1900b97f7ed9e77114b63bb7b940a2594c05/Tasks/QDReader/README.md#L9-L30)列出 8 项，签到和领取签到奖励标为常开。[BoxJS 配置](https://github.com/Yuheng0101/X/blob/a9cd1900b97f7ed9e77114b63bb7b940a2594c05/Tasks/boxjs.json#L1457-L1498)列出 6 个默认关闭的可选任务，与[更新记录](https://github.com/Yuheng0101/X/blob/a9cd1900b97f7ed9e77114b63bb7b940a2594c05/Tasks/QDReader/CHANGELOG.md#L5-L18)吻合。说明中的「默认仅执行签到」不能据此解释成只发生一个动作。实际配置与运行结果分开判断。

| 证据 | 对 QDjob 的意义 |
| --- | --- |
| [签到通知](https://github.com/Yuheng0101/X/blob/a9cd1900b97f7ed9e77114b63bb7b940a2594c05/Tasks/QDReader/README.md#L11-L16)区分已签、本次成功与失败。[更新记录](https://github.com/Yuheng0101/X/blob/a9cd1900b97f7ed9e77114b63bb7b940a2594c05/Tasks/QDReader/CHANGELOG.md#L32-L35)提到跳过已签到。 | [本地执行器](QDjob/QDjob.py#L1071-L1075)有两条不同的成功消息。[报告](QDjob_editor/runtime/run_reports.py#L34-L39)已按精确终态区分，计数仍沿用执行器口径。两者都没有证明奖励已领取。 |
| [配置来源](https://github.com/Yuheng0101/X/blob/a9cd1900b97f7ed9e77114b63bb7b940a2594c05/Tasks/QDReader/README.md#L55-L58)有明确优先级。[通知](https://github.com/Yuheng0101/X/blob/a9cd1900b97f7ed9e77114b63bb7b940a2594c05/Tasks/QDReader/README.md#L95-L99)可借助外部模块。 | 能在 Node.js 或青龙启动不能证明全部依赖可自托管。独立版本表显式标出来源，报告端继续只做通知预览。 |
| [使用说明中的依赖声明](https://github.com/Yuheng0101/X/blob/a9cd1900b97f7ed9e77114b63bb7b940a2594c05/Tasks/QDReader/README.md#L134-L141)提到第三方接口、加密网关与非官方性质。[仓库声明](https://github.com/Yuheng0101/X/blob/a9cd1900b97f7ed9e77114b63bb7b940a2594c05/README.md#L1-L19)列出使用与传播限制。 | 所查文件树未见通用开源许可文件。未将脚本引入镜像，也没有向它提供账号、请求或日志。不能据此认定可替换闭源通信和登录。 |

**核对范围。** [固定提交](https://github.com/Yuheng0101/X/tree/a9cd1900b97f7ed9e77114b63bb7b940a2594c05/Tasks/QDReader)的主分支可达历史中，该目录涉及 9 个提交，脚本涉及 7 个提交。逐一核对 7 份脚本，均为单行，均未发现 `sourceMappingURL`（源码映射引用）。[目录最后一次变更](https://github.com/Yuheng0101/X/commit/4c2d672cc134a2595483d58ef50131497abc7ab5)为 2026-05-20。此快照脚本 569,540 字节，SHA-256 为 `e50c4292b49287b9a39eb6c36ebad702ad44200eccacdc92f4ce82a5a5ddd3f2`。该目录历史共出现 7 个路径，包含说明、变更记录、环境示例、三份平台配置和一份脚本。未在其中发现拆分的开发源码、测试或网关服务。单行特征本身不能证明源码不可读或依赖关系，依赖判断以作者声明为准。

**如何复核。** 在该仓库的完整主分支历史中运行以下只读 Git 命令，分别统计目录提交、列出脚本提交和核对当前文件指纹。无需执行脚本。

```bash
ref=a9cd1900b97f7ed9e77114b63bb7b940a2594c05
git rev-list --count "$ref" -- Tasks/QDReader
git log --format='%H %as' "$ref" -- Tasks/QDReader/qdreader.js
git show "$ref:Tasks/QDReader/qdreader.js" | sha256sum
```

### 与本地 10 类任务逐项对照

名称来自[任务配置](QDjob_editor/core/web_config.py#L21)，实际启用顺序和条件见[任务编排](QDjob/task_processor.py#L133)。下表依据公开说明、各项目配置和阅文文档分类。「有对应说明」表示功能目标相似，不能据此认定实现兼容。

| 本地任务 | 公开证据 | 适合借鉴或保留的行为 |
| --- | --- | --- |
| 签到任务 | QDReader 分列签到结果与领取签到奖励 | 报告已区分此前已签与本次成功 |
| 激励碎片任务 | QDReader 单列激励碎片 | 独立显示子任务进度和未完成原因 |
| 章节卡任务 | QDReader 的每日任务涉及惊喜福利，无法确认为[额外章节卡任务](QDjob/QDjob.py#L1746) | 与每周兑换分列，独立计数 |
| 广告加点任务 | 未核实阅读页同一任务 | 保留[剩余项目待解锁](QDjob/QDjob.py#L1367)提示，避免把部分结果解释为全部到账 |
| 天降福利任务 | 未核实同一活动 | 区分本轮没有活动与请求失败 |
| 游戏中心任务 | 安卓界面方案描述了游戏奖励 | 将任务完成和领取确认分开记录 |
| 每日抽奖任务 | QDReader 与安卓界面方案均提到抽奖 | 区分抽奖机会用完、执行完成与结果未知 |
| 每周自动兑换章节卡 | QDReader 明确提到周日兑换 | 独立开关，非周日不计为漏跑 |
| 章节卡信息推送 | QDReader 有章节卡查询开关，与[本地查询](QDjob/QDjob.py#L2363)目标相似 | 分别确认数据源与通知送达 |
| 阅读时长上报 | 阅文列出合作方阅读时长回传 | 适用对象不同，尚无个人任务可替代的依据 |

## GitHub 公开仓库核对

旧地址 [JaniQuiz/QDjob](https://api.github.com/repos/JaniQuiz/QDjob) 与[当前仓库](https://api.github.com/repos/qdjob/QDjob)返回的仓库编号均为 `995388034`。本地 `HEAD`、本项目远端主分支和上游主分支在核对时都指向 `957fa21e0870`。工作区的未提交改动另计。

### 上游直接派生的 12 个仓库

从 [GitHub 派生列表](https://api.github.com/repos/qdjob/QDjob/forks?per_page=100)取名单，用 `git ls-remote --heads --tags` 核对 13 个分支和标签所指的 29 个不同提交。上游主分支有 160 个可达提交。逐个比对后，只有 `76aab339c819` 未包含在这段历史中，它仅新增一个工作流文件。表中链接固定到核对时各自主分支的提交。

| 仓库 | 主分支提交 | 结果 |
| --- | --- | --- |
| fujunchao/QDjob | [957fa21](https://github.com/fujunchao/QDjob/tree/957fa21e0870997bb48b7bb4f3b8115a4980f75a) | 本项目，与上游相同 |
| hwsmh/QDjob | [be0a424](https://github.com/hwsmh/QDjob/tree/be0a424f6abb79f61fc81bfa1373b16b01d5794e) | 保留旧设备管理文件，与 v1.4.4 相同 |
| duststarxc/QDjob | [be0a424](https://github.com/duststarxc/QDjob/tree/be0a424f6abb79f61fc81bfa1373b16b01d5794e) | 同上。额外的[推送分支](https://github.com/qdjob/QDjob/pull/28)已合入上游 |
| zGitzp/QDjob | [9a587d4](https://github.com/zGitzp/QDjob/tree/9a587d4c86c3c907009f72b328a975c1c69405c9) | 保留旧设备管理文件，与 v1.4.4 相同 |
| SaltFish-X/QDjob | [291d8a7](https://github.com/SaltFish-X/QDjob/tree/291d8a74a94831bce41e4255b63d57b23e62f7b7) | 同上 |
| XziXmn/QDjob | [4d72616](https://github.com/XziXmn/QDjob/tree/4d72616637f2335f50ebee68615b42c33200d3b8) | 保留较早的设备管理文件，文件对象为 `7981e0c071e4` |
| wanzi6666/QDjob | [e348bbd](https://github.com/wanzi6666/QDjob/tree/e348bbd58eb74a83b6702d3c5b277e761b5ae59b) | 上游旧提交，早于设备管理文件加入 |
| lcxqwe/QDjob | [74717a7](https://github.com/lcxqwe/QDjob/tree/74717a79d6274710568d4cd2232ef12957635126) | 同上 |
| Zhao14584/QDjob | [76aab33](https://github.com/Zhao14584/QDjob/commit/76aab339c819710d2c345be9591f057dc2808c8f) | 从 `c1c393d` 新增定时工作流，业务源文件未变 |
| currpa/-xx | [d89e400](https://github.com/currpa/-xx/tree/d89e4003e6d56dbfbfee5b141027bfcd5c523f30) | 改名的派生仓库，主分支仍在上游历史中 |
| Shawn220528/QDjob | [7c24b71](https://github.com/Shawn220528/QDjob/tree/7c24b71b74946dfed19d39b57030ed6e87bfa941) | 上游旧提交，早于设备管理文件加入 |
| jjsisjjz/QDjob | [0c2a43b](https://github.com/jjsisjjz/QDjob/tree/0c2a43b2b00e06607d5ce70b6a575d704dd51e97) | 同上 |

另查了[公开合并请求](https://github.com/qdjob/QDjob/pulls?q=is%3Apr)和[按仓库名搜索的结果](https://github.com/search?q=QDjob+in%3Aname+fork%3Atrue&type=repositories)。另有 3 个被 GitHub 标为源自 `kekewind/QDjob` 的旧派生仓库，不计入上述 12 个。[Sirhexs](https://github.com/Sirhexs/QDjob/tree/ba7b796b4052be2b79e7a21f6b459e51ddc634b0) 和 [qiutao1204](https://github.com/qiutao1204/QDjob/tree/cb09ff34ae76c8ec0989701a73a4e54f8b58232f) 的主分支已包含在上游历史中。[Yefori-Go](https://github.com/Yefori-Go/QDjob/tree/9facddcfac853d9cbc4c96c2567451f170a18c7e) 对应未合并的 [#12](https://github.com/qdjob/QDjob/pull/12)，与未合并的 [#9](https://github.com/qdjob/QDjob/pull/9) 一样，业务源码仍导入缺失模块。

### 退回旧版本能否避开闭源依赖

上游 160 个可达提交中，[初始提交](https://github.com/qdjob/QDjob/commit/8d0193e6678e470e886438509333ca08600cba50)没有 Python 源文件。其余 159 个提交都包含 `QDjob.py`，按文件内容去重后得到 34 份。逐份解析 Python 语法树，**34 份均导入 `enctrypt_qidian`**。整个提交历史的文件名中没有出现该模块的源文件。回退到 v1.4.4 可以查到历史管理代码，仍然无法从这些公开文件单独构建业务执行器。

复核时可在完整历史的仓库运行以下只读命令。历史文件名检查忽略大小写，无法排除改名实现或不可见仓库。

```bash
git rev-list --count 957fa21
git log 957fa21 -m --no-renames --name-only --format= | sort -u | grep -Ei '(^|/)(device_manager\.py|enctrypt_qidian\.py|encrypt_qidian\.py|login\.py|login_data\.json|_embedded_data\.py)$'
git diff --name-status fe28a3a 8623ab1 -- '*device_manager.py'
git ls-tree a7243eb QDjob_editor/device_manager.py QDjob_editor/versions.json

# 按 Git 文件对象去重，逐份检查主程序是否导入该模块。只解析源码，不执行历史程序。
python3 - <<'PY'
import ast
import subprocess


def git(*args):
    return subprocess.check_output(['git', *args]).decode('utf-8-sig')


paths = ('QDjob.py', 'QDjob/QDjob.py')
lines = git('rev-list', '--objects', '957fa21', '--', *paths).splitlines()
objects = {oid for oid, _, path in (line.partition(' ') for line in lines) if path in paths}
imports = 0
for oid in objects:
    tree = ast.parse(git('cat-file', 'blob', oid))
    imports += any(isinstance(n, ast.ImportFrom) and n.module == 'enctrypt_qidian'
                   for n in ast.walk(tree))
print(len(objects), imports)  # 34 34
PY
```

### 其他人怎样调度 QDjob

[2061360308/QDjob-Daily](https://github.com/2061360308/QDjob-Daily/blob/f8a190ecec39d40e6aa3f0973b90392a5063dbc9/.github/workflows/qdjob-daily.yml#L155-L162)有独立的定时工作流。它和下列 6 个派生项目的默认分支都引用上游 Linux 发行程序。只查看了工作流源码，未运行这些项目。

| 工作流 | 对项目有用的做法或限制 |
| --- | --- |
| [linoomp](https://github.com/linoomp/QDjob-Daily/blob/7941d8c2aa1e1cf96e3fca8840b811d001485675/.github/workflows/qdjob-daily.yml#L6-L31) | 手动默认只检查，避免取消正在运行的批次，并设总超时。适合用来设计独立的预检查入口。 |
| [cainwy](https://github.com/cainwy/QDjob-Daily/blob/3388871c1c357c5e0df34594efa36a2c694bfd9f/.github/workflows/qdjob-daily.yml#L22-L24) | 串行执行。其互斥范围只覆盖自身工作流。原版与候选端仍要分别确认提交权。 |
| [HKOWL](https://github.com/HKOWL/QDjob-Daily/blob/902e0c4472cfb6f108aa045391fd0dfd3ed4bd4b/.github/workflows/qdjob-daily.yml#L184-L191)、[kannikaka](https://github.com/kannikaka/QDjob-Daily/blob/b69cb6cde60995ee702187b086ed3e823527f3e5/.github/workflows/qdjob-daily.yml#L155-L173) | 运行后安排收尾步骤。沿用本项目的批次编号和脱敏摘要，区分退出码和业务完成情况。 |
| [SaltFish-X](https://github.com/SaltFish-X/QDjob-Daily/tree/f8a190ecec39d40e6aa3f0973b90392a5063dbc9)、[thomasmolover](https://github.com/thomasmolover/QDjob-Daily/tree/f8a190ecec39d40e6aa3f0973b90392a5063dbc9) | 主分支与原项目同一提交，按一份实现计算。 |

## 官方渠道与安装包能补充哪些信息

[阅文开放平台](https://open.yuewen.com/developGuide/index)提供企业合作接入。[文学接口目录](https://open.yuewen.com/docsv2/wxhz/)列出书籍信息、卷、章节目录和合作方数据回传。[用户认证文档](https://open.yuewen.com/docsv2/wxhz/1030.html)属于企业机构合作。若获得对应合作权限，书目和章节信息可与[现有目录查询](QDjob_editor/webapp/web_service.py#L406)对照。未查到这些接口可以代表起点读书个人账号执行签到、领取奖励或确认个人购买状态的文档。无法判断购买状态时继续保留未知。

本次重新校验了用户提供的[安装包指纹](DEVELOPMENT_PLAN.md#L21)。应用清单显示 `com.qidian.QDReader`、`7.9.420`、`1656`，对应版本表中的一行。Android 清单记录的最低和目标平台级别为 21 和 30，无法据此推导项目的 `sdkversion`。只对资源表中的界面文字做预设词语的精确匹配，没有运行客户端或读取账号数据。

最有价值的界面提示是「已签到」与「签到成功」、「已完成」与「待领取」「已领取」。这些词在资源里出现，无法单凭词语确定它们所在的页面或服务端结果。[上游签到分支](QDjob/QDjob.py#L1072)确实区分了此前已签到与本次成功，[游戏任务](QDjob/QDjob.py#L1854)也区分了完成和领取。新版[报告汇总](QDjob_editor/runtime/run_reports.py#L34)对两种签到结果分别标注。

2026-12-13 的只读历史回放覆盖 35 批、436 个已启动任务和 302 个完成项。其中 19 项本次签到成功，11 项今日已签到。其余 24 条签到任务明细保持原分类，不由差额推算失败或到账。只保存固定分类，不触发补跑。[重采副本比对](HANDOVER.md#签到说明升级的只读复核)保留了严格核对条件。

## 阶段 7D · 上游构建资料与阅文官方接口复核（2026-12-15）

### 上游 `v1.4.5`

本地 Git 远程只读核实到标签 `QDjob_v1.4.5` 指向提交 `8623ab17565bae5fca6bb41e8c28fdf5559300f7`；仓库 `main` 仍在 `957fa21e0870997bb48b7bb4f3b8115a4980f75a`。标签页面列有 Linux amd64、Linux arm64 和 Windows 发行附件。**已有发行二进制，不等于公开源码可复现构建，也不证明该附件可安全地嵌进本项目服务。**

我只读审阅了公开标签文件树和构建入口，没有下载附件、启动程序或读取任何账户资料。标签树包含 `QDjob/requirements.txt` 和编辑器依赖清单，但没有本项目可验证的完整容器构建/工作流定义及依赖哈希锁。`QDjob_editor/gen_embedded.py` 以未公开的 `login_data.json` 为输入；README 也把 `QDjob/enctrypt_qidian.py`、`QDjob_editor/core/Login.py`、`QDjob_editor/core/enctrypt_qidian.py` 和 `login_data.json` 列为非公开内容。主程序直接导入加密/签名模块。因此，现有文件还不能构成无缺件的可重建、可审计生产构建。这里仅描述本次检查的公开标签，不能推断上游内部是否另有未公开构建系统。

上游文档说明可从 WebUI 调用现有可执行文件，也支持在手动入口单次上报阅读时长；这些运行说明不是独立的、稳定的结构化业务 API 契约。即使拿到 v1.4.5 Linux 二进制，仍需由上游确认发行指纹、工作目录和配置读写边界、验证码/登录处理、退出状态、任务开关语义及调用支持范围，才能在隔离容器中做兼容验收。

### 阅文开放平台范围

官方[开放平台接入指南](https://open.yuewen.com/docsv2/guide/1000.html)要求合作方联系商务、注册并审核，再取得 `appKey` 等产品参数。[文学 API](https://open.yuewen.com/docsv2/wxhz/)涵盖书目信息、目录内容及合作方订单/阅读时长数据回传。单独的[用户认证流程](https://open.yuewen.com/docsv2/wxhz/1030.html)是合作方应用把自有用户令牌交给阅文，再由阅文回调合作方接口换取该合作方用户的 `openid`。这不是起点个人账号的通用登录接口。

本次查阅的公开文档没有给出 QDjob 所需的个人账号登录、签到、游戏任务领取、福利任务或章节卡兑换接口。**这仅表示在所查的官方文档范围内没有找到相应支持契约，不宣称阅文没有任何其他未公开或需授权的接口。** 不应把合作方阅读时长回传解释为代表个人账号执行起点任务的权限。若用户能取得阅文对该业务的书面授权和接口文档，应再单独评审适用范围、账号同意、签名密钥保管、限流、失败重试和人工验证流程。

### 本项目部署边界与决策

- 0.2.0 离线 Compose 栈提供档案管理、模拟执行、采集和只读报告。`compose.execution.yml` 与 `compose.orchestration.yml` 固定使用模拟入口；发行白名单只含任务编排器和模拟入口，不含上游业务主程序及闭源登录/通信模块。
- 执行服务虽有显式 `--executable` 接口，且沿指定工作目录启动，但当前正式 Compose 没有把生产程序接入该开关。这只是预留的进程托管能力，不构成通过兼容性、权限或业务验收的集成。
- 本次新增发行工具 `compare`，以可信 SHA-256 校验正式包后逐项比对本地白名单源码，避免把本地工作树误认为现网发行内容。与正式 0.2.0 比对时，发现 9 个路径有差异；该结果**只说明源码与 ZIP 不同，不说明服务器正在运行哪一个版本**。

**结论：**可继续迭代 Linux Docker 下的档案、模拟、报告和外部进程托管边界；不应在本轮接入或启动真实 QDjob。要进入真实业务集成，先获取受支持的完整构建资料或明确的授权接口，再用无真实账号的 Linux 隔离环境完成单次、最小权限和结构化结果验收。生产切换仍须单独走 [HANDOVER.md](HANDOVER.md)。
