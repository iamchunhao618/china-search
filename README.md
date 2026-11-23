# China Search · 场景搜索 Skill + Python

面向小红书、大众点评、携程、B站、高德、闲鱼和淘宝的检索工作流。**0.5.1** 修复小红书的前置等待流程，加入阶段诊断、清理确认和一次受限重试，私有插件升级至0.2.1。参数及定时任务配合见 [商品与监控](docs/marketplaces.md)，修复证据见 [小红书验收](docs/xiaohongshu-0.2.1.md)。

Codex 中可选择 `$china-search`，例如「用 `$china-search` 找科大东区附近的江西菜」。技能通过相对路径调用随包 CLI，安装后的使用不依赖开发项目的位置。

## 0.4.0 场景策略

| 场景 | 实际工作方式 |
| --- | --- |
| 和朋友聚餐、网红餐馆、正宗当地菜 | 小红书发现近期候选，点评核分店/预算/评价，高德比较指定起点的路线 |
| 旅行策划、机酒、火车、门票 | 携程查具体条件，小红书补玩法，地图排动线，点评补餐馆，按需补B站介绍 |
| 约会、Citywalk、雨天、亲子、周末 | 区分场所类别、当日适用规则和体力需求，串成片区内可执行的安排 |
| 历史科普、教程、出行前预习 | B站筛主题、作者、时长与内容层级，按需补一手来源 |

例如可以直接说：

- 「周六4个人从科大东区出发，人均100，找最近比较火、适合聊天的餐馆，帮我对比点评评价和公交时间。」
- 「下个月从合肥去南京玩两天，比较火车和住宿，安排小红书上的打卡点、当地菜，再找两条B站介绍视频。」
- 「这周末合肥下雨的话，安排一个不太累的室内约会，吃饭加看展。」

场景入口在 [SKILL.md](SKILL.md)，详细策略按需读取 [聚餐](references/dining.md)、[旅行](references/travel.md)、[出游](references/outings.md)、[视频](references/learning.md)。工具分工和小红书页面搜索回退见 [调用说明](references/tools.md)。策略不会把小红书点赞当口碑、把点评评价数当已读评论，或把地图直线距离当步行时间。携程动态票价通过本机OpenCLI/浏览器读取，随包Python没有统一票价封装。

## 安装到其他项目

从 [GitHub Releases](https://github.com/iamchunhao618/china-search/releases/tag/v0.5.1) 下载 `china-search-0.5.1.zip`。在目标项目的 PowerShell 中运行以下命令。

```powershell
New-Item -ItemType Directory -Path '.agents\skills' -Force | Out-Null
Expand-Archive -LiteralPath '下载位置\china-search-0.5.1.zip' -DestinationPath '.agents\skills' -Force
& '.\.agents\skills\china-search\china-search.ps1' doctor
```

解压后应存在 `.agents/skills/china-search/SKILL.md`。首次使用复制同目录 `.env.example` 为 `.env`，填写 `AMAP_API_KEY=你的高德Web服务Key` 即可；修改后下次调用自动生效。升级不覆盖已有 `.env`。跨系统可用 Python 3.11+ 直接运行随包的 `scripts/china_search.py`。缺依赖时在相同解释器环境中安装 `requirements.txt`。OpenCLI 与 Browser Bridge 按使用环境单独安装。[Codex 技能说明](https://learn.chatgpt.com/docs/build-skills)

需要重建 release 时运行 `python scripts/build_release.py`。ZIP 仅包含明确列出的技能、运行代码和相关说明，附 SHA-256 校验文件。

项目内的 [工作流说明](docs/china-search-skill-draft.md) 可供其他环境参考。

## 快速运行

Windows 包装入口会查找 Python 3.11 或更高版本。需要手动指定解释器时，可在当前终端设置环境变量。

```powershell
$env:CHINA_SEARCH_PYTHON = 'C:\Path\To\Python\python.exe'
```

首次从源码运行时，使用同一个 Python 解释器执行 `python -m pip install -r requirements.txt` 安装依赖。

```powershell
.\china-search.ps1 doctor
.\china-search.ps1 search "粤菜" --platform dianping --city "合肥"
.\china-search.ps1 search "江西菜" --platform amap --city "合肥" --near "中国科学技术大学东校区" --types 050000
.\china-search.ps1 route --origin '117.267,31.836' --destination '117.28,31.85' --mode walking
.\china-search.ps1 fetch "https://you.ctrip.com/travels/huangshan19/4032520.html"
.\china-search.ps1 fetch "https://www.bilibili.com/video/BV16v411B7Lb/" --backend opencli
```

`fetch` 默认优先用 OpenCLI 读取大众点评商家、B 站 BV 视频元数据和携程游记。其他 URL 或 OpenCLI 未安装、未连通时用公开 HTTP。指定 `--backend http` 可直接读取公开页。目标站要求登录、验证或拒绝时停止。

`search` 在只搜索大众点评且给了城市时优先用 OpenCLI。其他搜索由宿主接手，退出码 20 表示尚未联网搜索。可以显式指定 `--provider native`，也可以指定 `--provider opencli` 禁用降级。

OpenCLI 路径实测版本为 `2.0.2`。需要安装时运行 `npm install -g @jackwener/opencli@2.0.2`，在授权的 Edge 或 Chrome profile 安装并启用 Browser Bridge，再用 `opencli doctor` 检查连接。项目的 `doctor` 报告是否找到了 OpenCLI 入口。[OpenCLI 安装文档](https://opencli.info/docs/guide/installation.html) · [Browser Bridge](https://opencli.info/docs/guide/browser-bridge.html)

使用高德时，将项目根目录的 `.env.example` 复制为 `.env`，填入 Web 服务类型的 `AMAP_API_KEY`。配置按当前目录、Skill 目录和系统环境变量的顺序读取。`doctor` 会显示配置状态和来源。路线示例中的坐标仅用于演示格式。 [高德搜索与路线](docs/amap.md)

需要独立的 Python 搜索服务时，可在 `.env` 填写 `TAVILY_API_KEY`，然后显式选择Tavily（可能消耗服务商额度，不自动启用）：

```powershell
.\china-search.ps1 search "黄山 两日游攻略" --platform ctrip --provider tavily
```

完整命令、字段和退出码见 [docs/cli-contract.md](docs/cli-contract.md)。可选人工登录浏览器见 [docs/browser-search.md](docs/browser-search.md)。

安装为 Python 包后可调用：

```python
from china_search import search, fetch, route

plan = search("STM 扫描隧道显微镜 原理", platform="bilibili")
# 这一查询返回 handoff_required，由 Agent 的已有搜索工具执行。
page = fetch("https://you.ctrip.com/travels/huangshan19/4032520.html")
# 联网/权限不足时抛出带 code 的 SearchError；CLI 会转为 JSON。
```

## 当前能力

| 能力 | 状态 |
| --- | --- |
| 问题路由、站点搜索计划、来源规范化 | 已实现并有离线测试；原生搜索由 Agent 执行 |
| OpenCLI 详情和大众点评搜索 | Edge 已登录 profile 实测通过大众点评搜索和商家详情、B 站视频元数据、携程游记正文 |
| 多平台场景编排 | 0.4.0 Skill按场景选择工具和交叉核实；逐场景全链路在线验收尚未完成 |
| 小红书站内发现与正文 | 本机OpenCLI内置搜索曾因新版输入框适配失败，浏览器页面回退搜索和6篇正文读取实测成功 |
| 高德城市和周边地点搜索 | 已实现，支持地标歧义处理、坐标、半径和 POI 类型；本轮使用模拟 API 验证 |
| 高德步行/公交/驾车路线 | 0.4.0 新增，返回路线距离和预计秒数；模拟API验证，真实Key验收待做 |
| 携程机票/火车/酒店动态查询 | 由Skill调用本机OpenCLI/浏览器，本轮核查了帮助与参数；不能据此声称实际报价已验收 |
| 四平台 HTML 元数据/正文/JSON-LD/内嵌状态解析 | 已实现并通过合成样本测试；真实页面适配可能需要更新 |
| 携程/点评可见评论样本，小红书已加载评论 | 保守解析；只标 partial，不自动翻页 |
| 本机公开页 HTTP | 代码实现；携程样本直连因域名解析到私网或保留地址被拒，宿主网页工具成功读取同一页 |
| Tavily Basic Search | 显式 opt-in；模拟响应测试通过，未使用实际 Key 验证 |
| 四平台专用浏览器搜索/读取 | experimental；当前未安装浏览器依赖，未在线验收 |
| 用户提供字幕的 SRT/VTT/B站 JSON 导入 | 已实现；不下载视频，不声称独立核对 BV |
| 在线字幕抓取、弹幕、全量评价 | 未实现 |

不同平台不共享账号，未知值保留 null；B站简介与字幕分开。此版本不实现隐藏接口签名、验证码绕过、Cookie 导出或平台写操作。

## 验证

```powershell
python -m unittest discover -s tests -v
```

测试使用明确标记的合成 HTML 与模拟 HTTP，不把它们算成平台在线成功。当前的真实宿主搜索演示和脚本网络限制见 [docs/implementation-status.md](docs/implementation-status.md)。已有可行性研究仍保留在 [docs/china-search-feasibility.md](docs/china-search-feasibility.md)。
