# China Search Skill 技术可行性研究

核查日期：**2026-11-01（北京时间，UTC+08:00）**。范围：小红书、大众点评、携程、Bilibili；OpenAI Skills 的产品边界；轻量架构和开发决策。本轮仅研究、查源码和少量只读验证，未创建或安装 China Search Skill，未开发平台适配器，未登录账号或购买 API。

## 1. Executive Summary

**建议进入范围明确的 MVP；不建议现在承诺“四个平台免登录、完整正文和评论、长期稳定”的统一搜索产品。MCP 不是本地版本的前置条件。**

| 核心问题 | 结论 | 主要证据 |
| --- | --- | --- |
| 纯 Skill 能否实现？ | 能组织站点搜索、打开详情、摘录证据和跨平台比较；前提是宿主已有这些工具。不能增加索引覆盖、网络权限或平台授权。携程公开文字场景已见有效样本；小红书近期笔记和点评差评不足以保证。 | 官方 [O1] [O4]；测试 W01–W11 |
| Skill + Python 能否实现？ | 能增加确定性的解析、规范化、缓存和可选数据入口；必须有可执行环境、依赖和网络。现有源码证明多种入口存在，但本轮没有任何本机平台 HTTP 请求成功，不能宣称四平台脚本跑通。 | [O3] [O7]；L01–L05；[R2] [R3] [R6] [R7] |
| 哪个平台最容易？ | 按“能读到文字、形成有出处的回答”衡量，是**携程公开景点、酒店和攻略页面**。B站视频发现和元数据也容易；完整视频总结取决于字幕，难度明显更高。 | W04–W07、W10 |
| 哪个平台最困难？ | 综合商户实体、分店、评分、人均和可信差评，**大众点评最难形成可靠的完整链路**。若强调“无登录搜索最近笔记”，小红书同样是主要障碍。不是简单的网站可达性排序。 | W01–W03、W08–W09；[R4] [R6] [P6] [P7] |
| 是否需要 MCP？ | 本地 CLI/IDE/具备本机执行器的 Work 不需要。若目标宿主只有远程工具、需要托管工具接口和集中授权，再考虑 MCP；它不会修复平台数据入口。 | [O5] [O8] [O9] |
| 推荐总体架构 | **一个编排 Skill + 宿主原生搜索/读取 + 按需运行的 Python 解析与证据模块 + 可选的独立浏览器会话**。各平台选择不同入口，MCP 最后包在外层。 | 第 8 节，设计建议 |

本次发现三项不能忽略的时效变化：

1. 官方现已描述 ChatGPT 的 Skills，以及插件内 Skills 在 Chat/Work 的使用方式；不能再笼统说“普通 ChatGPT 永远没有 Skills”。但账号资格、独立 Skill 与插件分发、代码工具权限仍有差异。[O1] [O2] [O5]
2. `Nemo2011/bilibili-api` 当前主仓库已归档，2026-07-06 的默认分支只保留停止维护声明。`SocialSisterYi/bilibili-API-collect` 也已归档。旧教程中的推荐不能原样照搬。[R10] [R11]
3. 本次打开的携程旧游记页写明，游记业务于 **2025-11-30 23:59** 停止运维、保留已发布内容，后续引向“笔记”。旧游记可读并不等于近期内容覆盖好。[T2]

## 2. 证据分级与研究边界

| 标记 | 含义 | 可以据此得出的结论 |
| --- | --- | --- |
| **T** | 本轮工具实际观察，包括成功和失败 | 只证明本次指定入口的结果，不外推稳定性或完整覆盖 |
| **O** | 官方产品/平台/工具文档 | 证明文档描述的机制、范围和限制；不代表账号已获权限 |
| **C** | 本轮读取了相关开源实现源码 | 证明代码实际存在、依赖和逻辑可核查；**未运行平台集成测试** |
| **H** | 设计推断或尚未验证的组合 | 必须进一步实现或测试，不能列为已具备能力 |
| **X** | 当前明显障碍或本轮失败 | 说明具体层次：宿主网络、工具读取、登录、维护或功能不匹配 |
| **V** | 第三方供应商自己的文档/报价 | 证明其提供了该产品说明；不是平台官方授权证明，也不是本轮可用性实测 |

这些标记不是从低到高的单一等级。例如，官方 API 确实存在（O），也可能完全不适合本项目；某开源模块有实现（C），也可能已失效。

本轮使用两种宿主搜索引擎作定向检索，另做独立终端网络探测，并通过 GitHub 连接读取仓库元数据、文件树和关键代码。没有发送未经授权的 Cookie、Token、账户信息；没有登录、破解验证、使用代理轮换或持续重试。搜索与网页读取工具没有返回原站 HTTP 状态时，本文均不补写成 `200`。

官方网页为滚动文档，未提供统一软件版本号。本文以核查日期和具体页面为准，不推定所有历史版本支持相同行为；本机 Codex CLI/IDE/App 的独立版本未测得。开源项目另记录 commit 和最近 push 时间。

## 3. OpenAI Skills 官方能力调查

### 3.1 格式、触发和安装

当前官方格式是目录内的 `SKILL.md`，YAML frontmatter 至少包含 `name`、`description`；可带 `scripts/`、`references/`、`assets/` 和可选的 `agents/openai.yaml`。Skill 是工作流及资源包；脚本由宿主执行工具运行。[O1] [O8]

Codex 的本地发现路径包括仓库各级 `.agents/skills`、用户 `$HOME/.agents/skills`、管理员和系统位置。项目共享可使用 `.agents/skills/china-search/`；个人本地使用可放用户路径。官方也推荐用插件分发可安装工作流。不同产品的个人 Skill 管理或同步路径不能当作通用的本地发现标准。[O1] [O5]

可显式调用：ChatGPT 通过 `@` 选择；Codex CLI/IDE 使用 `/skills` 或 `$skill-name`。也可根据 description 隐式匹配；Codex 的 `allow_implicit_invocation: false` 可关闭隐式调用。触发是模型选择机制，不是强制调度或成功保证。[O1]

### 3.2 脚本、网络与依赖的边界

| 问题 | 核查结论 | 依据/限定 |
| --- | --- | --- |
| `SKILL.md` 能引用 Python 吗？ | 能；可指示执行相对路径下的脚本。 | O：[O1] [O7]；需要 shell/代码执行器 |
| 脚本能访问公网吗？ | 取决于执行器、沙箱、网络策略、DNS、代理和域名限制；Skill 本身不能开通。 | O：[O3] [O10]；T：本轮终端 DNS 失败 |
| 能用 requests/httpx/BeautifulSoup 吗？ | 在有 Python 且已安装或允许安装依赖的环境中能用。 | 本机 Python 3.11.4 检测到 requests、httpx、bs4；只验证安装可发现，未验证平台联网 |
| 能用 Playwright 吗？ | 可以作为普通本地依赖；另需匹配浏览器二进制及系统条件。 | O：[B1] [B2]；本机未检测到 Python Playwright，未安装 |
| 能用原生 Web Search 吗？ | Skill 可以指导已有搜索工具使用 `site:`、关键词变体和日期约束。 | O：[O4]；T：携程/B站检索成功 |
| Web Search 可用代表 Python 可联网吗？ | **不代表**。托管搜索与本地命令网络是独立权限面。 | O：[O4] [O10]；本轮恰好观察到这种分离 |
| 可自动安装依赖或开启网络吗？ | 不应依赖这种假设；受管理员策略、审批及运行方式限制。 | O：[O3] [O10]；建议预置固定依赖，按能力降级 |
| 纯 Skill 可处理复杂跨平台工作流吗？ | 可以做规划、检索、证据核对和写作；不能弥补不可访问的数据。 | H，基于上述机制与本次样本 |

官方本地配置中存在 `web_search` 的 cached/live/indexed/disabled 等模式，以及 workspace-write 的网络配置。这些是宿主配置，不是 Skill 参数；本轮没有修改任何网络或权限配置。对“最近”“实时价格”应确认 live 能力和原页时间，不能把搜索缓存的抓取时间当发布时间。[O3] [O4]

### 3.3 不同产品环境的兼容性

| 环境 | Skill 发现/安装 | Python 搜索脚本能否直接运行 | 登录浏览器/公网边界 |
| --- | --- | --- | --- |
| **Codex CLI，本地** | 官方支持本地 Skill 目录及插件 | **有条件能**：解释器、依赖、执行权限齐备 | 网络另受沙箱约束；独立浏览器会话需另外配置 |
| **Codex IDE Extension，本地或远程开发环境** | 官方支持 Skills；工作目录随执行端而定 | **有条件能**，运行在 IDE 所用执行端 | SSH/容器/WSL 中的 Python 不自动拥有桌面 Chrome 的会话 |
| **Codex App / ChatGPT Desktop 中的 Codex，本机工作** | 当前官方文档支持 Skills/插件 | **有条件能**，由本机执行器完成 | 受本机授权、网络策略和浏览器工具可用性约束 |
| **Codex Cloud** | 按云任务配置提供 Skill/仓库资源 | **有条件能**，在云执行器中运行 | 不自动取得本机文件、Cookie、浏览器；云网络另配置 |
| **ChatGPT 网页端普通 Chat** | 符合资格的账号/工作区可用 Skills；插件内 Skills 也有官方支持 | **不能一概保证**。有 Skill 不意味着有联网 shell；代码分析环境也不等于用户本机执行器 | 只有搜索/连接器时，只能使用这些工具或读取说明，不能凭目录执行本机脚本 |
| **ChatGPT Work，本地电脑能力可用** | 支持工作流 Skills/插件 | **有条件能**；本次 Windows 会话实际运行了本机 Python/Node | 本轮终端与托管搜索权限不同，且浏览器工具初始化失败 |
| **ChatGPT Work，云端/未连接本机** | 支持工作流和已批准工具 | 看云执行器能力；即使可执行 Python，也不意味着可访问目标站 | 不应假定可访问已授权的本机浏览器；连接电脑离线时能力会变 |
| **ChatGPT 自定义插件 / MCP** | 插件可带 Skills、MCP 或两者 | 由服务端或连接的执行器运行；不是普通聊天自动运行本机 Python | 远程服务连接和账户授权独立管理；本机 stdio 与远程 HTTP 不可混为一谈 |

依据：[O1] [O2] [O5] [O6] [O7] [O9] [O10]。Help Center 目前列出符合资格的 Business、Enterprise、Healthcare、Edu 用户；Learn 页面也描述了跨产品插件和独立 Skill 的分发。两者范围不同，本文不据此承诺所有 Plus/Free 账号具有相同菜单或能力。**本会话可用不等于所有普通网页对话可用。**

直接回答执行问题：把带 Python 的 Skill 放进支持 Skills 的本地 Codex，且解释器/网络配置正常，可以经 shell 运行；放进只有搜索或远程连接器的 Chat，则 Python 文件只是资源，实际搜索仍由已有工具完成。若会话既没有联网执行器，也没有搜索、浏览器或远程数据工具，就只能利用说明，无法真正发起在线检索。若连 Skills 机制也没有，把 Markdown 粘进对话只能作为当轮提示使用，不构成自动安装。

### 3.4 登录会话的可行做法

Playwright 官方支持 `storage_state` 复用已授权状态，也支持专用 `user_data_dir` 的 persistent context。首次人工登录/验证可能需要可视窗口；之后能否无头运行取决于站点和会话有效性，不能保证。状态文件可能含敏感凭据；不进入项目仓库或报告。[B1] [B2]

不要默认读取普通 Chrome 主资料：Playwright 文档明确提示，自动化默认 Chrome profile 不受支持，应使用专用目录；同一资料目录不能被多个浏览器实例同时占用。[B2] 若宿主已有经授权的浏览器控制工具，可在该工具范围内直接操作会话，但不代表 Python 可导出其 Cookie。云端也不能自动继承这些状态。

## 4. 四个平台独立分析

### 4.1 小红书

| 路线 | 实际能力与限制 | 证据及取舍 |
| --- | --- | --- |
| A：站点检索/公开页 | 可以尝试 `site:xiaohongshu.com/explore`、完整分享链接与关键词变体；索引不是完整站内搜索，最新排序和评论覆盖无保证。本轮示例未确认一条相关真实笔记。 | T/X：W01、W02。可作发现线索，不能作为“最近热门笔记”完整数据源 |
| B：官方 API | 电商平台目录以订单、商品、库存等为主；授权流程面向店铺。Marketing/蒲公英平台面向投放和商业合作数据。**未找到可由普通个人直接申请的全站任意笔记搜索/评论 API 文档。** | O：[P1]–[P4]。不是“没有任何开放平台” |
| C：Python HTTP/HTML | `ReaJason/xhs` 和 MediaCrawler 有关键词搜索、笔记详情、评论实现；涉及 Web 内部接口、会话及签名依赖。前者还解析页面内嵌状态。它们不是官方开放 API；仅 requests 并不能去掉这些前提。 | C：[R2] [R3]。本轮未执行；不建议作为默认免登录入口 |
| D：授权浏览器 | 已登录页面的搜索、排序、详情和已加载评论有真实实现可参考。遇到登录/验证则暂停交给用户；动态评论需有明确数量和滚动上限。 | C：[R1]；O：[B1] [B2]。H：独立 Playwright 适配；不保证所有环境无头可用 |
| E：开源组件 | Go 的 xiaohongshu-mcp 可拆出浏览器业务层；Python 的 xhs 可直接作为库但维护滞后；MediaCrawler 体积、依赖与许可证不符合轻量默认目标；OpenCLI 有现成命令但依赖浏览器扩展及本机 daemon。 | C：[R1] [R2] [R3] [R9]；详见第 5 节 |
| F：第三方 API | TikHub 文档提供 App V2 搜索、排序和发布时间过滤；报价与旧系列变更可核查，但未用 Key 实测，也未证明其平台授权及长期可用性。通用搜索 API 仅改善索引入口。 | V：[V1]–[V7]。作为可选试验适配器，不默认启用 |

功能评估：

| 需求 | 纯 Skill 本轮能力 | 扩展路线与证据 |
| --- | --- | --- |
| 关键词搜笔记 | 示例未成功确认（T/X） | 浏览器代码存在（C，[R1]）；第三方文档存在（V，[V7]） |
| 相关性/发布时间排序 | 搜索引擎排序不等于小红书排序 | Go 搜索代码有综合、最新及互动排序等筛选（C） |
| 标题、正文、作者、时间 | 本轮未取得相关笔记详情 | 详情状态解析实现存在（C）；各字段仍要逐条校验 |
| 赞、藏、评论计数 | 未实测 | 详情/搜索卡片可能含公开计数；不公开或缺失则 null，不能用 0 代替 |
| 评论正文 | 未实测 | [R1] 有评论加载和数量限制；不宣称全量 |
| 原始 URL | 相关笔记 URL 本轮未确认 | 保存真实搜索/分享返回 URL；身份 ID 与可打开链接分别保存 |
| 广告/商业合作判断 | 可设计分析规则，尚无样本验证（H） | 记录页面明确的赞助/合作标识；软性措辞只构成“可能推广”，不能证明隐性合作 |

链接设计要特别处理 `xsec_token`：已读源码将其与笔记 ID 一起传给详情读取；不能假定只留下 `/explore/<id>` 就永远可读。规范化 ID 用于去重，原始可访问 URL 保留必要参数；含访问性参数的链接按敏感程度限制日志暴露，Cookie/账户 Token 则绝不公开。[R1] [R2]

**推荐：A 作为轻量发现层；D 作为可选、经授权的增强层。** 若用户坚持全自动、无登录、最新笔记与评论俱全，本轮证据不足，应明确拒绝这项产品承诺。

### 4.2 大众点评

| 路线 | 实际能力与限制 | 证据及取舍 |
| --- | --- | --- |
| A：搜索/公开商户/榜单 | 本轮读到合肥探店页、相关商户链接和榜单中的店名、评分、人均；未确认“合肥土耳其餐厅”匹配项。公开探店文不等于商户全部评价。 | T：W03、W08–W09；[T4] [T5]。可作候选发现与交叉核查 |
| B：官方 API | 原北极星平台已公告迁往美团技术服务合作中心。合作方能力不自动等于公众商户搜索和完整差评开放；本轮未获得对应普通个人 API 权限文档。 | O：[P5]。旧点评 API 教程不能直接视为当前入口 |
| C：Python HTML/JSON-LD | 有解析商户、评分和 review_all 的源码，但依赖页面形态；部分项目会缺字段或静默返回空。`cn-scraper-mcp` 的 city 参数未用于搜索 URL，固定为城市 1。 | C：[R6]。合肥搜索会查错城市，不应直接复用 |
| D：授权浏览器 | qianwj/dp-mcp 用本地 persistent browser，解析搜索和商户页面，并识别登录/验证；读取的只是实际加载的评论。是否能运行尚未实测。 | C：[R4]；O：[B1] [B2]。还受平台条款约束 |
| E：开源组件 | [R4] 结构清楚、可剥离 TypeScript 业务层，但未发现 LICENSE；[R5] 用 Python/Playwright，主功能偏分类/地区商户列表；[R9] 有城市解析、店铺搜索及详情。 | C。不要把全部候选都当成通用关键词搜索 SDK |
| F：第三方 API | 通用 SERP API 可返回已索引点评链接；本轮没有核实到足以推荐的、具平台授权与稳定负评覆盖的专用供应商。 | V/H。不能因服务商售卖数据就认定授权充分 |

功能评估：

| 需求 | 本轮结果/建议 |
| --- | --- |
| 城市+关键词商户搜索 | 示例匹配未验证成功；必须绑定城市和分店。源码中的上海固定值是实质缺陷（C） |
| 地址、分类、评分、人均 | 公开页可有部分字段（T）；每项保留来源和观测时间，未知为 null |
| 商户详细信息 | 找到真实移动商户链接，但后续读取超时（T/X）；不能算可靠详情端到端成功 |
| 用户评价 | 探店页正文可读（T）；商户评价列表、分页与差评抽样未取得 |
| 正面与负面评价 | 仅在拿到评论正文及评分后分类；未取到差评必须说“未取得”，不能说“没有差评” |
| 榜单/特色餐厅 | 合肥公开榜单可读（T）；搜索摘要和详情返回的店铺集合不同，需记录具体快照 |
| 可核查商户链接 | 探店页可提供商户链接（T）；不要把榜单总链接假装成某一分店详情 URL |

平台公开协议对未认可程序/非正常浏览的数据抓取有明确限制；用户同意登录并不自动获得平台批量采集授权。[P6] [P7] 因而“技术上能用浏览器”只获得 C/H 级结论，不能写成“正规开放 API”。本轮 robots 读取失败，未据此断言具体路径许可。

**推荐：A 为默认；D 仅作需要时的有限增强候选。** 要回答“结合评分和差评推荐三家”，必须先拿到三家同城分店的可核查页面与足够的评价证据；否则输出候选和缺口，或请用户提供可读链接/评价文本，不能假造排名。

### 4.3 携程 / Trip.com

| 路线 | 实际能力与限制 | 证据及取舍 |
| --- | --- | --- |
| A：搜索+详情 | 本轮完成关键词发现→游记原始链接→正文读取，并读到景点及酒店的部分公开点评。旧游记时效性差，新笔记覆盖需另测。 | T：W04–W06、W10。最适合先做文字版 MVP |
| B：官方 API | 旅游开放平台面向供应商/分销商，文档说明商品、下单、退订和核销等场景；Trip.com Connect 为合作入口。不能据此推断提供全站 UGC 搜索。 | O：[P8] [P9]。需申请、合同及权限核实 |
| C：HTTP/网页解析 | 景点、酒店和旧游记可尝试 HTML；CtripSpider 有景点详情/评论的内部 SOA 接口实现。OpenCLI 的 `ctrip search` 是目的地等联想，不是“攻略全文搜索”。 | C：[R7] [R9]。本机网络未通，不承诺 requests 即可稳定获取 |
| D：浏览器 | 动态酒店列表、日期相关价格、笔记页面可用授权浏览器研究；可视登录和人工验证是可能的前提。 | C：[R8] [R9]；H：本项目适配 |
| E：组件 | CtripSpider 面向景区批量评论，需大幅删减；trip-mcp 面向社区与发布，其 keyword 只是已加载标题的本地过滤；OpenCLI 可补目的地/酒店/景点，但有附加进程。 | C，详见第 5 节 |
| F：第三方 API | Onebound 文档列出景点/酒店搜索、景点详情和评论；实际套餐、缓存、字段、权限和成功率仍要测试。通用搜索 API 适合发现攻略链接。 | V：[V9] [V10]。本轮未使用测试 Key |

另发现携程官方域名入口 `www.ctrip.com/wendao/openclaw`；本轮打开无可读正文，未拿到可核查的鉴权、接口契约、配额或价格。**“携程问道 Skill/API”应列为下一轮官方入口核实项，暂不作为已确认可用 API。**[P10] 不能拿其他厂商文章替代携程正式授权文档。

| 需求 | 本轮结果/边界 |
| --- | --- |
| 景点、目的地搜索 | 黄山景区真实结果已找到（T）；站内联想实现存在（C），但尚未运行 |
| 攻略、游记搜索 | 命中旧游记并可读正文（T）；旧页公告显示业务停运，因此“最近攻略”仍要测新笔记入口 |
| 景点介绍、开放信息、点评 | 页面可读（T）；开放时间必须再与景区官方当天公告核对，本文不据样本推荐出行时间 |
| 酒店与评价 | 黄山国际大酒店原链接、地址、评分和部分带日期点评可读（T） |
| 公开价格 | 未得到绑定用户指定入住/退房日期、人数、房型和税费的当前房价；点评中的历史成交价不算实时报价 |
| 原链接 | 游记、景点、酒店均有真实 URL（T）；Ctrip 与 Trip.com 账号、库存、评价集合不假定互通 |

**推荐：A 首先交付；Python 优先做公开页解析和字段归一。** 实时报价、登录态新笔记、内部评论分页后置。不要为了价格功能搭建完整 OTA 爬虫。

### 4.4 Bilibili

| 路线 | 实际能力与限制 | 证据及取舍 |
| --- | --- | --- |
| A：搜索+视频页 | STM 查询得到多个真实 BV 链接；页面可读标题、UP 主、发布时间、简介。没有读到字幕、评论或弹幕。 | T：W07、W11；[T1]。可做视频发现和基于元数据的相关性判断 |
| B：官方开放平台 | 文档索引列账号授权、用户、稿件管理、授权后的数据开放、专栏、直播。未找到普通个人可用的全站视频搜索+他人字幕/评论通用开放 API。 | O：[P11]，目录来自检索结果；直接正文加载为空，权限细目未全部核实 |
| C：Python HTTP | MediaCrawler 当前有搜索、详情和评论实现；这些是 Web 内部接口，不是官方承诺。仅“api.bilibili.com 可见”不能推定无登录、无签名、无风控或长期稳定。 | C：[R3]。本机未跑通；原 API 库已退出维护 |
| D：浏览器 | 有会话的公开视频页面可研究详情、已允许展示的字幕和评论。字幕不存在、未获展示权限、读取受限是不同状态。 | C：[R9]；本轮未实际浏览器验证 |
| E：组件 | Nemo 主仓库和 API-collect 已归档；不推荐下载旧镜像当长期主依赖。OpenCLI 有搜索、详情、字幕代码；MediaCrawler 不能作为轻量、宽松授权 SDK 直接嵌入。 | C/X：[R3] [R9] [R10] [R11] |
| F：第三方 API | TikHub 有 Bilibili 产品系列，但本轮未逐个验证字幕/弹幕端点、字段或计费。通用 SERP API 只解决视频发现。 | V：[V5] [V6] [V8]。不能默认等于完整视频转录服务 |

| 需求 | 本轮结果/增强边界 |
| --- | --- |
| 按词搜视频 | 已取得 STM 相关结果（T） |
| 标题、UP 主、时间、简介 | 视频详情中可读取（T） |
| 播放、赞、藏等指标 | 页面出现数字，但部分没有可靠字段标签；本轮不把裸数字强行映射为指定指标。结构化实现可候选（C） |
| 字幕或文本信息 | **只取得简介，不是字幕**；字幕未取得，不代表视频没有字幕 |
| 评论、弹幕 | 未取得；相关源码存在也不等于已获得权限或已运行成功 |
| 基于字幕总结 | 只有获取允许访问的字幕正文后才能声称总结视频内容；当前仅能概述简介/元数据，不能假装看完 |
| BV 及链接 | `BV14k4y1G7bW` 与原链接已验证（T） |

OpenCLI 的字幕实现区分登录需求、字幕条目缺失、字幕 URL 为空与正文解析失败，并返回时间片段；这种状态拆分值得借鉴。其内部请求也存在签名和浏览器会话依赖，不是无条件可移植的公开 API。[R9]

**推荐：A 做发现与元数据；字幕作为独立的条件能力。** 若作者提供字幕文件或用户上传可合法使用的转录，可在本地总结；不默认下载音视频做 ASR，更不处理付费/会员访问绕过。

## 5. 开源候选：维护、许可证与可剥离性

下表的最近维护时间为 GitHub API 的 **`pushed_at`（UTC 日期）**，不是 stars 引起的 `updated_at`，也不是每个适配器都在该日更新。代码判断来自本轮读取；**所有候选均未在本机完成目标站集成运行**。许可证仅说明代码使用条件，不授予平台内容采集权。

| 项目与地址 | 最近 push / 当前许可 | 核心实现与真实能力 | 登录、部署、MCP 剥离与结论 |
| --- | --- | --- | --- |
| [xpzouying/xiaohongshu-mcp] [R1] | 2026-10-26；Apache-2.0 | Go/Rod 浏览器；`xiaohongshu/search.go` 实际导航搜索、设置排序并读取页面状态；`feed_detail.go` 读取详情及受限评论 | 本地浏览器、通常需用户登录。业务包与 MCP 处理层分离，能改为一次性 Go CLI；不是直接 `import` 到 Python。Python 调 HTTP 仍要保留服务；要无后台需改入口/生命周期 |
| [ReaJason/xhs] [R2] | 2025-07-01；MIT | requests 封装；`xhs/core.py` 有笔记搜索、HTML 详情及评论方法；依赖会话/签名逻辑 | 普通 Python 库，不需 MCP；某些签名方案另依赖外部进程或服务。维护滞后，本次未验证现接口；不建议生产主依赖 |
| [NanmiCoder/MediaCrawler] [R3] | 2026-10-27；**NON-COMMERCIAL LEARNING LICENSE 1.1**，GitHub 标为 NOASSERTION | 小红书与B站 client 有真实搜索/评论代码；还包括登录、存储与批量任务体系 | 本地 CLI 可运行，无 MCP 必要；常依赖浏览器和会话，不能当纯 httpx 脚本。许可证限制非商业学习及研究用途，不是 MIT/Apache 式宽松组件；不纳入默认可分发依赖 |
| [qianwj/dp-mcp] [R4] | 2026-08-18；完整文件树**未见 LICENSE** | TypeScript + playwright-core/Cheerio；`DianpingClient.search/details`、JSON-LD/DOM parser、会话状态识别及节流 | 专用持久浏览器会话。业务类与 MCP server 可分离为 CLI；Python 可调用 Node，但不是 Python 库。无明确许可证时不直接复制/再分发代码；可研究独立实现 |
| [shawnq-msft/mcp-dianping] [R5] | 2026-05-27；MIT | Python/Playwright；主要是分类、城市/地区商户列表和商户详情，未确认通用任意关键词搜索 | 需要本地 auth 状态。可拆业务逻辑，但静态检查见同步 `get_page` 与调用处 `await get_page(...)` 不一致，须先修验；不是可直接验收的搜索 SDK |
| [goesByhc/cn-scraper-mcp] [R6] | 2026-07-29；MIT | Python engine 与 server 分层；点评 engine 有 search/shop/reviews | engine 可普通 Python 调用，无需启动 MCP。已发现 `city` 未参与搜索 URL，城市固定 1；评分缺失又有默认 0 的风险。当前原样复用不适合合肥；评论解析脆弱 |
| [aglorice/CtripSpider] [R7] | 2026-02-23；MIT | requests/HTML 与内部景点详情、评论端点；按省/市/景区组织，不是攻略全文检索 | 源码存在无显式用户登录的调用路径，但不证明服务器当前接受。无服务/MCP 必要；批量线程、导出及网络安全遗留做法不适合本轮直接采用，只作为接口研究候选 |
| [Bill666666/trip-mcp] [R8] | 2026-10-03；MIT | TypeScript/Playwright 社区列表、详情及发布工作流；`search_destinations` 查编辑器地点候选；`list` 的 keyword 是当前已加载标题过滤 | 独立浏览器资料，不自动读取 Codex 浏览器 Cookie；Ctrip/Trip 分槽。可剥离 `TripService` 和 adapter 为 CLI，但不是全站攻略/酒店搜索组件；发布功能不进入本项目 |
| [jackwener/opencli] [R9] | 2026-10-26；Apache-2.0；package.json 版本 **2.0.2** | 有四平台命令。点评/小红书走浏览器；携程 search 是公开目的地联想；B站有搜索、详情和字幕实现 | 不需 MCP，但浏览器模式要求 Node >=20.18.1、Chrome 扩展与按需启动的本机 daemon。并非“零后台、纯 Python”。可作可选 CLI，或参考结构独立实现小范围能力；不要默认安装其所有写操作 |
| [Nemo2011/bilibili-api] [R10] | 2026-07-06；**已归档**；当前默认分支未见可用实现/许可证 | 默认分支只保留停止维护声明，不能把旧 README 或 PyPI 包当作当前维护证据 | 不作为新项目主依赖；不建议用来源不明的镜像替代维护保证 |
| [SocialSisterYi/bilibili-API-collect] [R11] | 2026-01-30；**已归档**，默认分支 deprecated | API 资料项目，不是可承诺运行的当前 Python SDK | 仅作历史线索；本轮未用它证明任意端点可用 |

### 5.1 本轮固定的源码快照

关键源码使用以下 commit 固定判断。链接均为 GitHub 原仓库，便于复核；本文只讨论相关只读部分，没有复制整套实现。

| 项目 | commit（缩写） | 本轮检查文件 |
| --- | --- | --- |
| 小红书 Go | `7797fd375aba` | [search.go](https://github.com/xpzouying/xiaohongshu-mcp/blob/7797fd375aba02dcd33afe143f6bee13e5870859/xiaohongshu/search.go)、[feed_detail.go](https://github.com/xpzouying/xiaohongshu-mcp/blob/7797fd375aba02dcd33afe143f6bee13e5870859/xiaohongshu/feed_detail.go)、service.go |
| xhs Python | `f4b62d9f8e40` | [core.py](https://github.com/ReaJason/xhs/blob/f4b62d9f8e4078e631fc6e4ec8e430bc711ee9f0/xhs/core.py)、LICENSE |
| MediaCrawler | `68d9ef1c1da2` | [LICENSE](https://github.com/NanmiCoder/MediaCrawler/blob/68d9ef1c1da22eab75940dfd7cec259907006538/LICENSE)、media_platform/xhs/client.py、media_platform/bilibili/client.py |
| dp-mcp | `7886cc2996ad` | [dianping.ts](https://github.com/qianwj/dp-mcp/blob/7886cc2996ad207e69b5277d83b6d28a422140e7/src/dianping.ts)、browser.ts、parser.ts、package.json、完整文件树 |
| Python 点评示例 | `8b861cf279ac` | [server.py](https://github.com/shawnq-msft/mcp-dianping/blob/8b861cf279ac8218357f2b03e3c8c2f44256414f/server.py)、mcp_pipe.py、LICENSE |
| cn-scraper-mcp | `f878f78f844e` | [dianping.py](https://github.com/goesByhc/cn-scraper-mcp/blob/f878f78f844ea55b48bdc39166ce96a07c7b8939/src/cn_scraper_mcp/engines/dianping.py)、LICENSE |
| CtripSpider | `4c7d80068e5a` | [xiecheng_api.py](https://github.com/aglorice/CtripSpider/blob/4c7d80068e5ab1b32506e61e25d224e4ea8a5864/xiecheng/xiecheng_api.py)、get_comments_pool.py、README.md |
| trip-mcp | `caa86399407f` | [adapters.ts](https://github.com/Bill666666/trip-mcp/blob/caa86399407f4cf42dd97fce9d1db4c3ec8cca25/src/adapters.ts)、service.ts、README.md、LICENSE |
| OpenCLI | `97dc0cd5214b` | [携程 search](https://github.com/jackwener/opencli/blob/97dc0cd5214b9602bcda78d7422f231ee8a803e9/clis/ctrip/search.js)、ctrip/utils.js、ctrip/attraction.js、[点评 search](https://github.com/jackwener/opencli/blob/97dc0cd5214b9602bcda78d7422f231ee8a803e9/clis/dianping/search.js)、bilibili/search.js、video.js、[subtitle.js](https://github.com/jackwener/opencli/blob/97dc0cd5214b9602bcda78d7422f231ee8a803e9/clis/bilibili/subtitle.js)、README.zh-CN.md、package.json、LICENSE |

### 5.2 MCP 能剥离到什么程度

剥离只是把“注册工具/传输请求”换成函数调用或一次性 CLI。Cookie、浏览器、平台签名、动态加载和网络需求仍然存在。

也需要公平区分 MCP 部署方式：本地 Codex 支持客户端以命令启动的 **STDIO 子进程**，不必另租服务器或长期手动运行 HTTP 服务；但连接期间仍有协议进程和配置成本。普通 ChatGPT 网页端通过插件使用远程 MCP，不会读取本机 `config.toml`，也不能把只在本机可达的 stdio 当远程工具。若将来需要兼容这类宿主，MCP 可能成为合理的分发层，而非必须避免的负担。[O11]

- **Python engine 已独立**：普通 Python import 最省事，但先解决功能和维护问题，如 [R6] 的城市缺陷。
- **TypeScript 业务类独立**：可改 Node CLI，再由 Python subprocess 调用；不必为了只读检索启动 HTTP/MCP server。
- **Go 浏览器业务层**：可改一次性 Go 命令，须编译或提供可信二进制。不能称作“几行 Python 即可剥离”。
- **宿主已有浏览器**：直接由 Skill 调用宿主工具可能最轻量；但 Python 无权假设该会话可被访问。
- **远程托管数据服务**：如只提供 HTTP，普通 Python 已可调用；只有目标宿主需要 MCP 工具发现/认证时才增加 MCP 封装。

## 6. 第三方服务、价格与数据覆盖

以下价格是 **2026-11-01 核查的公开页面**，以供应商届时控制台为准。本轮没有注册、付费或调用任何带 Key 的 API。供应商关于“实时”“覆盖”的说法均标为 V；没有足够证据把任何一家定性为已获四平台官方授权的供应商。

| 服务 | 覆盖与可获取内容 | 公开成本与限制 | 适合本项目的角色 |
| --- | --- | --- | --- |
| **Tavily** | 通用 Web Search，可限制域名、日期并请求内容；不保证目标平台完整正文、评论或未索引笔记 | 1,000 credits/月免费；PAYG $0.008/credit。Basic Search 1 credit、Advanced 2 credits；提取另计，不能把 credits 全当查询次数。[V1] [V2] | 原生搜索不可用时的替代 provider；仍需网络与 API Key |
| **SerpApi** | 提供包括百度在内的 SERP API；返回标题、链接、摘要等搜索结果；不是点评全评论或 B站字幕 API | 当前免费 250 searches/月、50/hour；Starter $25/月含 1,000、200/hour。旧资料的免费 100 次已不宜直接沿用。[V3] [V4] | 用第二索引补中国网站覆盖；效果须用同一查询集实测 |
| **TikHub** | 文档列小红书 App V2 搜索及排序/时间过滤，FAQ 宣称笔记、详情、评论；有 Bilibili 系列，字幕完整性未逐项核实 | 注册 $0.05 免费余额；并非每个端点接受免费额度；一般 $0.001–0.01/请求。FAQ 对小红书写 $0.01/次；最低充值 $5。默认速率及付费例外看端点。[V5] [V6] [V7] [V8] | 小红书可选试验；不能因支付成功就假设原站数据完整，需检查响应业务状态 |
| **Onebound/万邦** | 携程文档列景点/酒店搜索、详情、景点评论；不是已确认的全站攻略检索 | 本轮只确认文档与 B 类等计费分类线索，**未核实适用套餐单价、免费配额及速率**。文档显示默认 cache=yes，某些参数错误也可能计费。[V9] [V10] | 若需结构化旅游数据，先要求样本、更新策略与授权说明，再决定试用 |

时效判断：Tavily/SerpApi 的新请求也可能命中搜索引擎旧索引；TikHub FAQ 说每次请求实时返回，但它不等于每条数据的原始更新时间已验证；Onebound 明确有缓存开关。统一结果应保留 provider、是否缓存、抓取时间与内容发布时间，不能仅用 `retrieved_at` 声称内容最新。

个人成本示例（设计预算，不是本次账单）：若一条小红书查询用 1 次搜索、3 次详情、1 次评论，按每次 $0.01 是 $0.05；100 条约 $5，翻页/失败业务响应等可能增加费用。Tavily 若使用 100 次 Basic Search 是 100 credits，未计详情提取。**免费档不意味着免模型费用、免宿主订阅费或免维护。**

本次没有必要把全部供应商都接入。建议保留一个通用 SERP provider 接口，只有原生搜索明显不够时再选一家；平台专用收费 API 经过样本验证和条款核查后单独启用。

## 7. 轻量实测记录与能力矩阵

### 7.1 执行环境

本机：Windows，PowerShell **7.6.5**，Node **24.15.0**，Python **3.11.4**。`python` 的 WindowsApps 别名启动失败；随后用真实解释器绝对路径成功运行检测，确认 requests/httpx/bs4 可发现，Python Playwright 不可发现。没有安装依赖。

终端网络探测使用 Node 原生 `fetch`，与 requests/httpx 同属本机命令执行网络面；这是环境连通性测试，**不是四个平台 Python 适配器测试**。四个 GET 各一次、不同主机并行、15 秒超时，无登录、无 Cookie，无重试；实际均在 DNS 阶段结束。

托管搜索和网页读取属于另一个网络面：能返回已索引及可读取内容，但不公开原站 HTTP 状态、全部请求头或是否每次实时回源。浏览器自动化也属独立能力面；本轮初始化失败，没有页面 DOM、账号或会话验证结果。

### 7.2 本机请求日志

时间：**2026-11-01 22:48:34 北京时间**，对应 `2026-11-01T14:48:34Z`。

| ID | GET 目标与查询 | HTTP 状态 | 实际字段/结果 | 失败原因 |
| --- | --- | --- | --- | --- |
| L01 | `www.xiaohongshu.com/search_result?keyword=合肥 周末约会`（实际 URL 编码） | 无，未建立 HTTP 响应 | id、请求时间、request_url、异常；无结果/详情字段 | `getaddrinfo ENOTFOUND www.xiaohongshu.com` |
| L02 | `www.dianping.com/search/keyword/110/0_土耳其餐厅` | 无 | 同上 | `getaddrinfo ENOTFOUND www.dianping.com` |
| L03 | `you.ctrip.com/searchsite/?query=黄山 两日游攻略` | 无 | 同上；该候选查询参数本身也未验证有效 | `getaddrinfo ENOTFOUND you.ctrip.com` |
| L04 | `search.bilibili.com/all?keyword=STM 扫描隧道显微镜 原理` | 无 | 同上 | `getaddrinfo ENOTFOUND search.bilibili.com` |
| L05 | 本机 Python/依赖检测 | 不适用 | Python 3.11.4；requests=true、httpx=true、bs4=true、playwright=false | 原 WindowsApps 别名失败已定位，真实解释器可用 |

**解释：** 当前会话注明命令网络受限，观察到的事实是这些进程 DNS 失败。没有证据把它归因于四个平台各自封禁，也不能把失败率当作平台真实可用率。没有修改配置、提升权限或绕过限制。

### 7.3 托管搜索/网页读取日志

本节操作日期均为 2026-11-01；服务未返回每项精确请求时间或原站状态。`site:` 是查询约束，不是平台站内 API。搜索无相关命中指**本次返回中没有确认匹配**，不是证明平台上没有该内容。

| ID | 操作/请求类型 | 可观察结果与数据字段 | 内容层级、登录/付费及边界 |
| --- | --- | --- | --- |
| W01 | 两个搜索引擎分别检索 `site:xiaohongshu.com 合肥 周末约会`，补充关键词 | 未确认符合城市+主题的真实笔记；出现品牌活动/不相关页面 | 不能记录为笔记搜索成功；没有笔记正文或评论。未使用账号/付费 |
| W02 | 打开小红书 search_result 候选页 | 工具返回 `not accessible via this tool` | 工具不可读取，HTTP 不明；不能写成已观察到 CAPTCHA/403 |
| W03 | 两引擎检索 `site:dianping.com 合肥 土耳其餐厅`，补充“土耳其” | 返回其他城市餐厅和合肥其他类型探店/榜单，未确认目标匹配 | 目标搜索未验收；明确过滤苏州、义乌结果，不能算合肥餐厅 |
| W04 | 检索 `site:you.ctrip.com 黄山 两日游攻略` | 有真实游记和景点链接：[T2] [T3] | 搜索发现成功，正文需另读；部分游记年代较早 |
| W05 | 打开 [T2] | 标题、日期 `2021.09.18`、正文中的两日路线段落、业务停运公告 | 游记正文可读；不声称评论全量或当前路线有效；无需本轮传入登录信息 |
| W06 | 打开 [T3] | 景点名称、介绍、开放信息栏目、评分 `4.8/5`、点评总数、部分带日期点评正文 | 景点详情与**部分评论**可读；计数是快照，不是今天实时值或已取全量 |
| W07 | 检索 B站 STM 查询并打开 [T1] | `BV14k4y1G7bW`、标题、UP“元素魔方科研服务”、页面时间 `2023-07-25 02:41:31`、简介 | 搜索→URL→元数据成功；未取得字幕/弹幕/评论。裸数字没有可靠标签时不填 metrics |
| W08 | 打开点评公开探店页 [T4] 并跟随商户链接 | 探店标题、作者、时间 `2024-10-17 12:26:49`、正文；链接指向 `m.dianping.com/shop/1549141141` | 探店可读；商户链接存在，但后续详情展开返回超时，不能认定全部商户详情可读 |
| W09 | 读取合肥公开必吃榜 [T5] | 打开的页面含店名、分类、评分与人均；例如木桶记南七店的 `4.8`、`¥83/人` | 榜单样本可读；搜索摘要与详情返回不同条目集合，不能合并成同一实时完整榜 |
| W10 | 搜索并打开酒店 [T6] | 酒店地址、评分 `4.7`、带日期的部分住客点评与政策 | 搜索摘要与详情点评数不同（6,349 / 6,243）；记录各自快照，不能当作即时增减。无有效当前房价 |
| W11 | 打开 B站视频信息候选 API URL | 工具返回 `not accessible via this tool` | HTTP 未知；未取得 JSON，不能写成 API 成功 |
| W12 | 打开携程 searchsite、点评关键词搜索页 | 均返回工具不可读取 | 与公开详情页成功并存；不证明站内搜索的 JSON/DOM 可用 |
| W13 | 打开小红书/点评 robots.txt | 前者工具不可读取，后者超时 | 未确认本日 robots 内容，不引用别人的副本作为本轮实测 |
| W14 | 打开携程问道官方域名入口 [P10] | 无可读正文 | 官方 URL 存在不等于已取得 API 契约、免费额度或调用权限 |
| B01 | 创建隐藏的内置浏览器标签，尝试打开小红书搜索 | 工具报 `Tab 1 is not part of browser session` | **初始化/会话绑定失败**；未检查页面或登录。不是小红书平台拒绝，也不是 Playwright 测试通过 |

网页正文可读仅表示本轮工具无需我们提供账号或付费就拿到了内容；不能推断原站所有访问路径都免登录。正文长度、评论数与完整性都必须单独检验。

### 7.4 横向能力与路线矩阵

每格保留证据标记，不能把 C/H 当作 T。D/E 合并表示“浏览器方式及现有组件实现”，不是新增一种平台 API。

| 路线/功能 | 小红书 | 大众点评 | 携程 | Bilibili |
| --- | --- | --- | --- | --- |
| A 定向搜索示例 | X：未确认相关笔记 | X：未确认目标餐厅 | T：真实游记/景点 | T：真实视频/BV |
| A 公开详情正文 | 未验证 | T：部分探店；商户详情受阻 | T：游记、景点、酒店 | T：简介；字幕未取得 |
| A 评论 | 未验证 | 未取得商户评价列表 | T：部分景点/酒店点评 | 未取得 |
| B 官方通用全站 API | O：见电商/营销，目标权限未确认 | O：见合作平台，目标权限未确认 | O：见供应链，UGC 搜索未确认 | O：见授权/稿件管理，通用搜索字幕未确认 |
| C HTTP/解析实现 | C：有，会话/内部接口依赖 | C：有，城市/解析缺陷 | C：有，非全文攻略搜索 | C：有；常用历史库已归档 |
| D 授权浏览器 | C/H；本轮 B01 失败 | C/H；未实测 | C/H；未实测 | C/H；未实测字幕 |
| E 可复用组件 | Go/Node 可选；Python 旧库慎用 | Node 候选；许可/功能要核实 | 轻量公开页优先；其余需裁剪 | OpenCLI 候选；不依赖已停运主库 |
| F 付费数据增强 | V：TikHub | 未确认专用可靠供应商 | V：Onebound | V：TikHub 系列，细项未验 |
| 本机 HTTP 端到端 | X：DNS | X：DNS | X：DNS | X：DNS |

## 8. 评分与推荐架构

### 8.1 评分方法

沿用需求中的权重：能力 30%、稳定维护 20%、环境兼容 20%、部署简易 10%、成本 10%、安全及平台合规 10%。每项 1–5 分，越高越有利；总分 = 六项加权和，最高 5。**以下是工程判断，不是实测成功率、SLA 或法律结论。** 对未测试的浏览器/供应商能力只给候选估分。

| 平台 | 路线 | 能力 | 稳定 | 兼容 | 简易 | 成本 | 安全/合规 | 加权分 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 小红书 | A 原生检索/读取 | 1 | 2 | 5 | 5 | 5 | 5 | **3.20** |
| 小红书 | C 内部接口脚本 | 1 | 1 | 3 | 4 | 5 | 1 | 2.10 |
| 小红书 | D/E 授权浏览器 | 4 | 2 | 2 | 2 | 4 | 2 | 2.80 |
| 小红书 | F 专用供应商候选 | 4 | 3 | 3 | 4 | 2 | 2 | 3.20 |
| 大众点评 | A 原生检索/公开页 | 2 | 3 | 5 | 5 | 5 | 5 | **3.70** |
| 大众点评 | C HTML/内部解析 | 1 | 1 | 3 | 4 | 5 | 1 | 2.10 |
| 大众点评 | D/E 授权浏览器 | 4 | 2 | 2 | 2 | 4 | 1 | 2.70 |
| 携程 | A 原生检索/公开页 | 4 | 4 | 5 | 5 | 5 | 5 | **4.50** |
| 携程 | C HTTP/公开页解析 | 3 | 2 | 3 | 4 | 5 | 2 | 3.00 |
| 携程 | D/E 浏览器增强 | 4 | 3 | 2 | 2 | 4 | 3 | 3.10 |
| 携程 | F 专用供应商候选 | 4 | 3 | 3 | 4 | 2 | 2 | 3.20 |
| B站 | A 原生检索/公开页 | 3 | 4 | 5 | 5 | 5 | 5 | **4.20** |
| B站 | C 内部接口脚本 | 3 | 2 | 3 | 4 | 5 | 2 | 3.00 |
| B站 | D/E 浏览器增强 | 4 | 3 | 2 | 2 | 4 | 2 | 3.00 |
| B站 | F 专用供应商候选 | 4 | 3 | 3 | 4 | 3 | 2 | 3.30 |

说明：A 的部署和成本优势不能抵消“必须读取差评/字幕”的硬需求；小红书 A 得 3.20 也不代表够用。C 的评分考虑现有实现依赖和缺陷，不能代表所有未来 Python 实现。D/E 的能力 4 是源码候选覆盖估计，完整评论/字幕未证明。点评 F 未找到可比较的可靠候选，不打分；各平台 B 未取得目标 API 权限，不用合作平台的理想分数填空。MCP 是同一后端的外包装，不重复加能力分。

因此采用两道决策：**先检查必要字段、平台许可和宿主权限，再比较评分。** 可读链接/证据不足的方案即使总分高，也不能用于强结论；专用供应商必须另核实授权、样本及长期费用。

### 8.2 推荐分层

```mermaid
flowchart TD
    U["用户问题"] --> S["Skill：规划与证据规则"]
    S --> G["宿主能力检查"]
    G --> W["原生搜索与网页读取"]
    G --> P["按需 Python 解析与规范化"]
    G --> B["可选授权浏览器或 API"]
    W --> E["来源、时效与实体核对"]
    P --> E
    B --> E
    E --> A["带引用的回答与缺失说明"]
```

默认路径：**原生搜索 → 打开真实详情 → 提取带出处的字段 → 交叉核对**。Python 不是每一轮的必经层；宿主原生工具的返回也不强行交给 Python。需要稳定结构化提取时，再调用本地程序。浏览器和收费 API 是可选能力，不能静默要求用户配置一整套服务。

| 平台 | 默认路径 | 增强路径 | 失败后的实际交付 |
| --- | --- | --- | --- |
| 小红书 | 定向搜索，跟随真实公开分享链接 | 用户授权的专用浏览器；供应商试验另开关 | 说明近期笔记覆盖不足，返回已验证链接或请求用户提供可读笔记 |
| 点评 | 公开探店/商户/榜单发现，核对城市分店 | 条款允许范围内的授权浏览器 | 未取得差评就不做“差评分析完成”的推荐；展示证据缺口 |
| 携程 | 公开景点/酒店/攻略页 | Python 解析；必要时浏览器补动态字段 | 明确旧游记和部分点评边界；价格不明则不报价 |
| B站 | 视频搜索与详情元数据 | 允许访问的字幕、用户提供字幕或经过验证的组件 | 返回视频清单，说明当前总结仅依据简介；字幕未得不总结全片 |

### 8.3 建议目录与模块职责（设计，未创建）

```text
china-search/
├── SKILL.md
├── agents/openai.yaml
├── scripts/china_search.py
├── china_search/
│   ├── capabilities.py
│   ├── models.py
│   ├── normalize.py
│   ├── entities.py
│   ├── evidence.py
│   ├── cache.py
│   ├── adapters/
│   │   ├── ctrip_public.py
│   │   ├── bilibili_public.py
│   │   ├── xiaohongshu_browser.py
│   │   └── dianping_browser.py
│   └── providers/
│       ├── serp.py
│       └── optional_vendor.py
├── references/
│   ├── host-compatibility.md
│   ├── search-strategy.md
│   ├── evidence-policy.md
│   └── platforms/
│       ├── xiaohongshu.md
│       ├── dianping.md
│       ├── ctrip.md
│       └── bilibili.md
└── pyproject.toml
```

第一版只需要 `SKILL.md`、少量 references 和最小解析模块；目录是扩展设计，不是要求一次性创建全部空模块。

- `SKILL.md`：触发条件、平台选择、搜索预算、可用工具探测、正文与元数据区别、停止/降级规则；平台细节按需加载。
- `capabilities.py`：探测 Python/依赖/允许的网络/浏览器后端是否可用。原生搜索工具由 Agent 发现，不从脚本猜测或伪造 `web.run` 之类接口。
- `models/normalize/evidence`：字段类型、时区、计数单位、来源定位、缺失原因、原始返回和规范化输出的映射。
- `entities.py`：同一商户/景点候选匹配；不把同名当成同一实体。
- `adapters`：每站最小只读能力；`search`、`fetch`、`comments`、`transcript` 单独声明和开关。未支持的方法直接返回 unsupported。
- `providers`：标准 HTTP API 入口，不内置 API Key；无 Key 时可跳过，不影响纯 Skill 工作流。
- `cache.py`：可选 JSON/SQLite；会话状态独立存储，绝不跟内容缓存混在一起。

本地 CLI 的设计示例：

```bash
python scripts/china_search.py search --platform ctrip --query "黄山 两日游攻略" --limit 5
python scripts/china_search.py fetch --url "<真实搜索结果中的原始URL>"
```

这些是未来接口示例，**本轮没有实现、没有运行，也不代表宿主原生搜索可以被 Python 直接调用**。若只启用原生搜索，Agent 在工具层完成发现，Python 只处理已得到的详情或保存的文本。

### 8.4 返回结构与真实性约束

建议使用批次 envelope 与 item 分离。以下是字段规范，不是伪造的测试返回值：

```text
SearchBatch
  query, requested_platforms, effective_platforms
  requested_sort, applied_sort, applied_sort_source
  searched_at, provider, transport, status, errors[], items[]

SearchItem
  platform, kind, platform_id, canonical_url, original_url
  title?, author?, published_at?, published_at_raw?, timezone?
  snippet?, description?, body_text?, body_scope?
  metrics?, metric_units?, metrics_observed_at?
  reviews?, reviews_status, reviews_loaded_count?, reviews_total?
  transcript?, transcript_status, transcript_language?, transcript_kind?
  retrieved_at, origin_observed_at?, cache_status?
  availability{}, field_provenance{}, evidence[], limitations[]
```

约束：

1. 缺失正文、指标、评论或字幕用 `null` 加状态，不能塞空字符串或默认 0 冒充“没有”。`reviews=[]` 只用于已请求并确认可访问集合为空的情况；未抓到时为 null。
2. `snippet`、`description`、`body_text`、`transcript` 分开；B站简介不能填进 transcript。图片文字/OCR、视频硬字幕、外挂字幕和用户上传文本也分开标注。
3. `transcript` 若有，应包含语言、来源、自动/人工类型及时间片段。只拿到一页评论时记录部分、分页/过滤条件，不声称代表全体。
4. `field_provenance` 保存每个关键字段的原 URL、页面位置或 JSON 路径、观察时间、提取方式。解析没有标签的数值时宁可缺失。
5. 日期分开保存原始值与规范值；无法确认时区不盲加 UTC+8。搜索抓取时间、发布日期、最近修改时间不得互换。
6. 星级、人均、价格必须带平台口径。跨平台星级不直接平均；历史点评报价不填实时酒店价格。
7. `status` 区分 ok/partial/no_match/login_required/verification_required/rate_limited/network_unavailable/parser_changed/unsupported/permission_denied/provider_error。工具不可读与原站明确拒绝分开记录。

### 8.5 路由、去重、实体与信息质量

**按问题选择平台**：教程/学术视频先 B站；酒店/景点实用信息先携程；探店体验先小红书，有商户比较需求才补点评；跨平台景点判断优先携程+小红书，餐饮体验确有关系再查点评。需要“全部四站”时遵从用户，否则先 1–2 站、结果不足再扩大，避免四站各抓十条。

**去重**：同平台优先 platform_id（笔记 ID、shop ID、携程资源 ID、BV+分P）；再规范化域名、路径及无关追踪参数。保留可访问原链接和必要参数；短链只在安全、允许的导航下解析。跨平台用正文片段哈希/相似度识别搬运，相关转载不算独立证据；搜索摘要与详情是同一来源的两种视图。

**实体识别**：先城市/行政区/分店名，再名称别名、地址/商场楼层、公开电话或坐标。至少两个相互支持的字段后才建议合并；否则保留候选和不确定性。不同平台城市 ID 不互用，同品牌分店不合并，黄山市与黄山景区不合并。若有地图坐标，先确认坐标系与误差，不能直接比较 GCJ-02 与 WGS84。第一版可只做规则匹配和人工核对，不需要向量数据库。

**可靠性**：景区开放、票务规则和商户营业状态优先官方原页；平台体验是主观样本。记录体验发生时间、文本具体程度、明确商业标识及是否有消费证明。广告判断输出“页面标识”“疑似信号”“无法判断”及理由，不根据语气武断认定刷评。差评按卫生、服务、排队、噪音、位置、价格等问题归类，同时报告样本数/时间范围，不推导无法支持的总体差评率。

**时效**：用户说“最近”，先明确时间窗（缺省可设计为近 90 天并在回答声明），用可用筛选发现，再检查原页发布日期/体验日期。旧攻略可补背景，不能顶替近期体验。对当天开园、季节封闭和当前房价要求当日官方证据；无法取得就说明待核实。无法判定日期的内容不能默认为新。

**引用**：保存可打开原 URL、标题、作者/平台、原页日期、检索时间和短证据片段。输出时逐条结论关联来源；本地脚本返回链接不自动产生 ChatGPT 原生引用，需要宿主支持引用资源，或使用普通 Markdown 原链接。长评论/整篇文章不默认全文复制到报告；对完整性有要求时保留必要的局部证据而非海量内容副本。

### 8.6 请求预算、缓存与失败处理

建议默认预算为**每平台 1 次搜索、最多 3 个详情、确有需要才取 1 页评论**；请求串行、间隔至少 3–5 秒。这是本项目保守策略，**不是平台公布的安全频率或授权额度**。官方/供应商更严格的限制优先。遇 CAPTCHA、登录墙、403/429 或明确拒绝，立即停止该入口；不通过更换账号/IP、签名破解或换通道继续同一受限访问。

网络失败只做分类和可读降级，不在 Agent 内无限重试；解析器发现空壳页也不能返回“无结果”。同一次任务达到平台预算后停止，用已取证据生成 partial 回答。

第一版不需要 SQLite 服务或数据库服务器；单次任务用内存/JSON 证据即可。后续出现重复查询再用标准库 sqlite3 存 URL/ID、来源、字段快照和过期时间。缓存 TTL 可按风险设计：介绍 1–7 天、互动/评价摘要 1–24 小时、日期房价默认不复用；这些都是可配置建议，不是已测最优值。登录/验证失败不长期缓存成“内容不存在”，负缓存只用于短暂抑制重复请求。

浏览器按需启动，一个平台/账号串行上下文，使用后关闭；无头仍有浏览器 CPU/内存开销，本轮未测资源数字。只有对复用延迟确有要求时才评估常驻进程。SQLite、浏览器和 MCP 都不是为了目录形式统一而必须加入的组件。

## 9. MVP、开发顺序与验收门槛

### 9.1 分阶段范围

| 阶段 | 实现范围 | 明确后置的能力 | 验收结果 |
| --- | --- | --- | --- |
| **M0：纯 Skill，携程先闭环** | 使用宿主搜索发现景点/攻略→打开详情→分离正文/评论→原链接引用；加入日期与缺失提示 | 本机平台 HTTP、实时房价、新笔记全站搜索 | 能回答黄山攻略示例，逐项说明旧游记和点评样本边界 |
| **M1：B站发现** | 查询扩展、视频相关性、BV/UP/时间/简介和原 URL | 自动下载、全量评论/弹幕、必有字幕的承诺 | STM 查询真实清单；明确总结依据只是简介还是字幕 |
| **M2：最小 Python 包** | 先做携程公开页读取/归一、URL 约束、证据记录、错误分类；其他平台只声明实际能力 | 四站同构爬虫框架、服务器、向量库 | 在允许联网的本地执行器重新验证 HTTP；不能沿用本次 Web 工具成功作为脚本成功 |
| **M3：可选浏览器增强** | 先选小红书一个固定只读场景，再单独验证点评商户/分店/评价；专用 profile，用户人工登录 | 默认采集所有评论、自动处理验证、任何发布/点赞等写操作 | 成功/登录过期/验证/空结果均有可识别状态，并能停止 |
| **M4：有明确需求再扩展** | 合法来源字幕、经过验证的供应商、必要时 SQLite；最后评估 MCP 外包装 | 未获授权或无稳定来源的数据 | 每个新增功能都有独立样本、成本和权限说明 |

选择携程而非先绑定 B站 API 库，是本次证据带来的取舍：携程已有正文与点评的公开样本；B站成熟旧库归档，字幕链路未验证。若你的第一个真实需求就是找 STM 教程，可把 M1 提前，但仍只承诺视频发现。

### 9.2 进入正式开发前的具体检查

以下是下一阶段的验收计划，不是本次已完成测试：

1. **宿主契约**：记录实际 Codex/Work 版本、执行端、Python 路径、已批准网络范围和浏览器能力。原生搜索与脚本网络分别探测。不能把关闭沙箱作为安装步骤。
2. **固定小样本**：每个平台建立 5 条真实个人查询，涵盖城市/分店歧义、无结果、旧内容与需要正文场景。每平台至少 4 条能返回一个确切匹配的真实原链接，才标记“搜索支持”；这一比例是建议验收阈值，不是调研测得成功率。
3. **字段独立验收**：至少一个结果从搜索走到可读详情；评论、字幕、实时价格各自独立过关。只有标题/摘要的结果不能通过正文验收。
4. **可重复性**：在不同日期低频复测同组少量请求；记录缓存与账号状态。一次成功不足以升级为“稳定支持”。
5. **失败与安全行为**：注入本地缺依赖/断网、使用已知需要登录的公开入口，确认能解释失败，不把失败写成零评价；不试图触发或绕过平台风控。
6. **引用审查**：每条事实可回到原链接或明确的快照；对“最近”“适合约会”“差评多”等判断，能说明时间窗、样本和推断理由。

若小红书/点评未达到门槛，仍可发布“公开搜索增强”版，但能力清单须标为 experimental 或 partial；不要让 Skill 的自然语言描述超出实际功能。

### 9.3 是否值得继续

**值得做的目标**：一个可复用、知道何时搜索、能核对来源、能诚实降级的中国平台研究工作流。纯 Skill 已能交付其中相当一部分价值，Python 可逐步提高结构化质量。

**暂不值得投入完整实现的目标**：无登录、零服务器、零浏览器维护、四站完整实时正文/差评/字幕、跨所有 ChatGPT 环境直接运行。当前数据入口、权限和维护状态均不支持这样的承诺。

## 10. 已知风险与技术债务

| 风险/债务 | 本轮依据 | 处理方式 |
| --- | --- | --- |
| 宿主差异与产品变更 | 官方已区分 Chat/Work/本地/云；本轮 shell 与托管搜索网络不一致 | 运行时能力清单，不按产品名称硬编码“必可联网” |
| 维护终止 | B站两常用仓库已归档 | 不固定依赖已停运项目；每个 provider 可替换、可关闭 |
| 源码不符合功能宣称 | 城市固定值、编辑器候选、标题本地过滤、同步/异步不一致 | 代码审查与样本验收，避免只看 README/星数 |
| 许可证与再分发 | MediaCrawler 非商业限制；dp-mcp 未见许可 | 不直接嵌入不适合的代码；独立实现或先取得明确许可 |
| 平台访问条款 | 点评协议明确限制未认可的程序采集 | 每站独立核实授权范围；个人授权登录与平台授权分别管理 |
| 登录寿命与浏览器资料 | 浏览器会话受登录、设备、同 profile 占用等影响 | 专用资料、单会话串行、人工续期；不读普通主 profile，不外传状态文件 |
| 页面/内部接口变化 | 选择器、初始状态和非公开接口没有稳定性承诺 | 检测 parser_changed；保留小样本 fixture 和提取路径，失败时停用 |
| 缓存与时间错位 | 同一酒店搜索/详情计数不同；旧游记停运公告 | 字段级来源时间；不对不同快照做趋势推断 |
| 评价偏差 | 探店/热评/已加载片段不代表所有消费者 | 明示抽样方式、数量与时间；不把正评样本当零差评 |
| 正文误判 | B站简介可读但字幕未取得 | 独立正文与字幕状态；限制总结范围 |
| 注入与外链 | 搜索、评论、简介都是第三方内容 | 仅作为数据，不执行页面中的指令；URL 白名单、限制重定向和响应大小，阻止私网/本机目标 |
| 供应商成本及授权不透明 | 端点免费额度、业务错误、缓存口径不同 | 逐端点限额、用量记录；先核实样本与许可，不默认自动付费 |

robots.txt 是需要单独核查的抓取规则，既不是完整授权协议，也不是可以随意忽略的文件。本次两站 robots 未读成功，因此不编造允许列表。报告没有对任何具体行为作法律合规保证。

## 11. 参考资料与复核入口

所有下列页面、仓库和元数据的核查日期均为 **2026-11-01**。网页时间可能是搜索工具的缓存时间；源码证据固定到第 5.1 节列出的 commit。重要发现均已在正文就近标注。未读取到的页面和未运行的项目已经明确说明。

### 11.1 OpenAI 官方

| 编号 | 资料 | 本文用途 |
| --- | --- | --- |
| [O1] | Build skills（旧 `developers.openai.com/codex/skills` 本轮重定向至 Learn） | 格式、目录、安装范围、显式/隐式触发 |
| [O2] | Skills in ChatGPT，Help Center（页面显示约 12 天前更新） | 账号资格、上传、管理与工作区差异 |
| [O3] | Agent approvals & security | 沙箱、网络与审批；区别于名为 Codex Security 的代码扫描产品 |
| [O4] | Web search | 托管搜索与命令联网的区别、搜索模式 |
| [O5] | Plugins | Skills 与 MCP 的分发、Chat/Work、宿主权限 |
| [O6] | Get started with ChatGPT Work | 本地/云、连接电脑与同步限制 |
| [O7] | Skills，OpenAI API | 本地 shell/托管执行中的 Skill 机制，不外推至普通 Chat |
| [O8] | Skills – Plugins | 工作流与 MCP 工具的职责边界 |
| [O9] | Building MCP servers for plugins and API integrations | 远程 MCP 的适用场景 |
| [O10] | Permissions | 命令、搜索、连接器、MCP 和浏览器的独立权限面 |
| [O11] | Model Context Protocol（Codex MCP 文档重定向页面） | 本地 STDIO、远程 HTTP 与普通网页端的不同连接方式 |

### 11.2 平台与浏览器官方资料

| 编号 | 资料 | 核查结果 |
| --- | --- | --- |
| [P1] [P2] [P3] | 小红书电商平台、API 目录、店铺授权流程 | 可读；主要为电商与商家授权 |
| [P4] | 小红书 Marketing/蒲公英入口 | 检索可读，不能推定个人全站搜索权限 |
| [P5] | 原点评北极星开放平台迁移公告 | 2025 年迁移美团技术服务合作中心，需用当前合作能力核实 |
| [P6] [P7] | 点评用户服务条款、美团点评平台用户协议 | 可检索到抓取与程序访问限制；不将其简化为“登录即授权” |
| [P8] | 携程旅游开放平台公告 | 页面署名日期 2023-09-13，明确供应商/分销商场景 |
| [P9] | Trip.com Connect | 本轮正文仅加载提示；配合检索目录确认合作入口，权限细目未验 |
| [P10] | 携程问道 OpenClaw 入口 | 官方域名；正文未读到，API 契约未核实 |
| [P11] | Bilibili 开放平台文档 | 检索返回功能目录，直接打开为空；不夸大已逐页核实的范围 |
| [B1] [B2] | Playwright Authentication / BrowserType | 登录状态、专用资料目录、主 profile 与并发限制 |

### 11.3 项目、服务与测试原页

仓库 [R1]–[R11] 的功能、许可证、维护时间和关键文件见第 5 节。GitHub 元数据可用 `https://api.github.com/repos/<owner>/<repo>` 只读复核 `archived`、`pushed_at`、`default_branch`；不要以 `updated_at` 替代代码维护时间。

| 编号 | 资料 | 性质 |
| --- | --- | --- |
| [V1] [V2] | Tavily Pricing / Search API | 供应商报价与接口文档；未调用 |
| [V3] [V4] | SerpApi Pricing / Baidu Search API | 供应商报价与接口文档；未调用 |
| [V5] [V6] [V7] [V8] | TikHub Pricing / FAQ / App V2 Search / API 目录 | 供应商文档；本轮未用 Key 验证 |
| [V9] [V10] | Onebound 携程接口目录 / 景点列表 | 供应商文档；具体适用价格和成功率未知 |
| [T1] | B站 STM 示例视频 `BV14k4y1G7bW` | 搜索与详情元数据样本，字幕未取得 |
| [T2] | 携程《安徽黄山：四季旅游皆宜，选好出行日期》 | 2021-09-18 旧游记；正文及停运公告样本 |
| [T3] | 携程黄山风景区 | 景点详情与部分点评样本 |
| [T4] | 点评“在合肥，还有这样一家小店” | 探店正文与真实商户链接样本，非土耳其餐厅 |
| [T5] | 点评合肥必吃榜公开页 | 评分/人均样本；URL 来自检索，通配符参数不是账户凭据 |
| [T6] | 携程黄山国际大酒店 | 酒店详情、部分点评与跨快照计数差异 |

[O1]: https://learn.chatgpt.com/docs/build-skills
[O2]: https://help.openai.com/en/articles/20001066-skills-in-chatgpt
[O3]: https://learn.chatgpt.com/docs/agent-approvals-security
[O4]: https://learn.chatgpt.com/docs/web-search
[O5]: https://learn.chatgpt.com/docs/plugins
[O6]: https://learn.chatgpt.com/docs/get-started-with-work
[O7]: https://developers.openai.com/api/docs/guides/tools-skills
[O8]: https://developers.openai.com/plugins/concepts/skills
[O9]: https://developers.openai.com/api/docs/mcp
[O10]: https://learn.chatgpt.com/docs/permissions
[O11]: https://learn.chatgpt.com/docs/extend/mcp?surface=cli
[P1]: https://open.xiaohongshu.com/
[P2]: https://open.xiaohongshu.com/document/api?apiId=29209&apiNavigationId=66&apiParentNavigationId=14&gatewayId=103&gatewayVersionId=1661&id=13
[P3]: https://open.xiaohongshu.com/document/developer/file/38
[P4]: https://ad-market.xiaohongshu.com/
[P5]: https://open.dianping.com/
[P6]: https://h5.dianping.com/app/m-static-base-page/dpuserservice.html
[P7]: https://i.meituan.com/about/mt-agreement
[P8]: https://ttdopen.ctrip.com/apiplatform/help-detail.do?no=88
[P9]: https://connect.trip.com/
[P10]: https://www.ctrip.com/wendao/openclaw
[P11]: https://openhome.bilibili.com/doc
[B1]: https://playwright.dev/python/docs/auth
[B2]: https://playwright.dev/python/docs/api/class-browsertype
[R1]: https://github.com/xpzouying/xiaohongshu-mcp
[R2]: https://github.com/ReaJason/xhs
[R3]: https://github.com/NanmiCoder/MediaCrawler
[R4]: https://github.com/qianwj/dp-mcp
[R5]: https://github.com/shawnq-msft/mcp-dianping
[R6]: https://github.com/goesByhc/cn-scraper-mcp
[R7]: https://github.com/aglorice/CtripSpider
[R8]: https://github.com/Bill666666/trip-mcp
[R9]: https://github.com/jackwener/opencli
[R10]: https://github.com/Nemo2011/bilibili-api
[R11]: https://github.com/SocialSisterYi/bilibili-API-collect
[V1]: https://www.tavily.com/pricing
[V2]: https://docs.tavily.com/documentation/api-reference/endpoint/search
[V3]: https://serpapi.com/pricing
[V4]: https://serpapi.com/baidu-search-api
[V5]: https://tikhub.io/pricing
[V6]: https://tikhub.io/zh/faq
[V7]: https://docs.tikhub.io/420136398e0
[V8]: https://api.tikhub.io/
[V9]: https://open.onebound.cn/help/api/xiecheng.readme.html
[V10]: https://open.onebound.cn/help/api/xiecheng.item_search_scenic.html
[T1]: https://www.bilibili.com/video/BV14k4y1G7bW/
[T2]: https://you.ctrip.com/travels/huangshan19/4032520.html
[T3]: https://you.ctrip.com/sight/huangshancity120061/64844.html
[T4]: https://m.dianping.com/discovery/1800281012
[T5]: https://plat.dianping.com/app/femember-musteat-web/musteat-rank?cityid=110&latitude=*&longitude=*&mina_name=dianping-wxapp&notitlebar=1&ranktype=3&token=*
[T6]: https://hotels.ctrip.com/hotels/450942.html
