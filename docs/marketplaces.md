# 闲鱼、淘宝、京东及价格监控

## 0.7.0 的变化

三个平台都改用本项目自己的页面读取，不再依赖 OpenCLI 内置的商品命令。排序依据、偏好设置和比价规则见 [结果怎么排序](ranking.md)。

| 平台 | 读取内容 | 联网验证 |
| --- | --- | --- |
| 闲鱼 | 首页候选，另向闲鱼请求一次“个人闲置”、价格或城市筛选。描述、想要数、卖家信息 | 搜索和“个人闲置”筛选可用（6 秒，58 条候选）。打开详情页时要求人工验证，已停止 |
| 淘宝 | 价格、付款人数、店铺和标签。详情页的商品价、规格、店铺评分 | 搜索可用（3 到 6 秒，48 条候选）。详情页读到一次，第二次打开时要求人工验证，已停止 |
| 京东 | 价格、销量、自营和店铺标记。详情页的价格、评价数和好评率 | 登录后可用。搜索约 4 秒，30 条候选，价格排序和价格筛选有效。详情 4 秒，单个商品的价格监控采样成功 |

以上为 2026-12-30 的结果。读不到时会返回 `parser_changed` 或站点要求，不会编造价格。

- **淘宝的销量排序、价格排序和价格筛选没有生效。** 参数已写在网址里，淘宝仍按综合顺序返回，点页面上的“价格”也一样。程序会检查返回顺序。站点没有照办时，只在首页候选里排序和筛选，并在 `limitations` 里写明。
- **淘宝搜索价和详情价可能不同。** 同一商品搜索页显示券后 149 元，详情页先显示标价 299 元。详情页只读到标价时，`display_price.basis` 为 `item_list_price`，价格监控不会把它和券后价当成涨跌。这条新规则只用仿造页面测试过。
- **京东价格取到手价。** 有政府补贴或优惠时，`price_note` 写明价格类型，`original_price` 是划线价。补贴资格需自行确认。
- **二手和拆封商品单独标记。** 京东和淘宝里的这类商品标为 `variant`，不计入新品比价。搜索词写了“二手”时除外。
- **还没有核对：** 闲鱼的价格筛选、价格排序、详情页和修正后的鱼小铺判断，京东的销量排序和好评率，以及淘宝和闲鱼的联网价格监控。

### 价格监控

- `--platform` 可用 `xianyu`、`taobao` 或 `jd`，`--seller` 限定卖家类型。闲鱼默认个人。
- 新建的关键词监控只统计型号相符、价格可信的商品，被排除的条目和原因写在 `excluded`。
- 以前建立的监控保留原来的编号和取样方式，历史可以继续比较。

以下是 0.5.0 接入时的记录，其中的命令仍然可用。

2026-11-16 调研后接入。Python/Skill 版本为0.5.0，私有插件和运行版本为0.2.0。

## 调研与选型

| 项目 | 已核对能力 | 本轮用途 |
| --- | --- | --- |
| [OpenCLI](https://github.com/jackwener/opencli/tree/v2.0.2/clis) | 本机2.0.2提供闲鱼 search/item 与淘宝 search/detail，Apache-2.0 | 复用现有 Edge 和只读命令 |
| [ai-goofish-monitor](https://github.com/Usagi-org/ai-goofish-monitor) | Playwright、AI筛选、多任务与通知 | 参考产品能力，未集成其后台 |
| [super-ai-goofish-monitor](https://github.com/LinBlink/super-ai-goofish-monitor) | SQLite、趋势分析和任务管理，LICENSE为MIT | 参考按采样保存历史的方案 |
| [TaobaoProductMonitor](https://github.com/cmrhyq/TaobaoProductMonitor) | FastAPI、价格历史、SKU快照，LICENSE为Apache-2.0 | 核对价格条件与错误语义，保留现有项目架构 |

实现使用本项目现有 OpenCLI 接入，并独立编写商品规范化与 SQLite 历史功能。第三方项目的能力描述尚未逐项本机部署验收。

## 本地命令

从项目/技能根目录运行。

```powershell
.\china-search.ps1 search 'PS5 艾尔登法环 光盘' --platform xianyu --limit 5
.\china-search.ps1 search 'PS5 艾尔登法环' --platform taobao --limit 3
.\china-search.ps1 fetch 'https://www.goofish.com/item?id=商品数字ID'
.\china-search.ps1 price-watch create --query 'PS5 艾尔登法环 光盘' --require PS5 --exclude 兑换码 --exclude 空盒 --exclude 封面 --interval-minutes 1440
.\china-search.ps1 price-watch list
.\china-search.ps1 price-sample watch_返回的ID
.\china-search.ps1 price-history watch_返回的ID
.\china-search.ps1 price-watch pause --watch-id watch_返回的ID
```

监控固定商品时以 --url 替换 --query。淘宝监控加 --platform taobao。标题筛选并不能证明相同SKU或成色。新记录包括有来源的展示价，实际成交价格、议价、补贴资格与库存仍需确认。

数据默认写入项目/技能目录的 local-output/price-history.sqlite3，可在本机 .env 设置 CHINA_SEARCH_DATA_DIR 指定数据目录。数据库与凭据均不进入 release。定义相同的监控重复创建返回同一ID，重复采样在设定间隔内复用上次结果，并发采样先保存占位。进程异常中止的占位在五分钟后记为 interrupted，随后遵守原有间隔。失败和空样本保留记录，不当作零元商品。

## GPT 定时任务

[官方任务说明](https://help.openai.com/en/articles/10291617-scheduled-tasks-in-chatgpt)说明定时任务可以使用受支持的应用。该说明未逐一保证自定义私有 MCP 插件受支持，须检查当前账号任务入口及一次实际任务运行。

在支持该连接的任务中，保存“调用 China Search 的 price_sample，watch_id=实际ID，再用 price_history 比较最近样本。报告同链接改价、样本中位数、样本量和来源。验证或离线时报告缺口。”随后配置用户指定的频率和时区。工具仅保存定义时，scheduling=external_scheduler_required。时间调度和通知由宿主负责。

本机必须在计划时间唤醒联网，保持 Edge 登录、Browser Bridge 和私有隧道在线。本功能按周期采样，只记录开始采集之后的历史。

## 2026-11-16 验收记录

- 91 项自动化测试通过，包括 URL 限制、金额掩码、同商品身份、筛选、SQLite 重试幂等、并发占位、失败缺口和中断恢复。
- 闲鱼与淘宝搜索各读到真实商品卡片及展示价。闲鱼样本包含兑换码、封面等低价候选，须按商品条件筛选。
- iPhone 13 128G 的5条闲鱼候选中，3条通过标题包含/排除词筛选，已验证本地采样、历史读取和间隔内复用。样本范围有限，未独立核实每台手机的实际成色。
- 两条闲鱼商品详情的上游返回 no_match。成功详情解析路径通过离线样本测试，实网详情仍待修复或上游适配。
- 淘宝商品详情已读取标题，上游价格缺少可靠定位，金额按契约置空。
- 网页私有插件已升级0.2.0，App ID、插件身份及私有范围保持原配置。MCP已发现10项工具。
- GPT创建了一次性连接验收任务。通过任务页“立即运行”成功调用 status 和 price_history，读到0.2.0及不存在监控ID的 invalid_input。随后将同一任务改为价格采样验收，通过“立即运行”调用 price_sample 与 price_history，正确返回同一真实快照，cached=true。按计划时刻自动触发尚未验证。
- 本次用 iPhone 13 128G 建立了验收监控，测试后暂停。首个真实快照保留在本机。长期监控的具体型号、版本、成色与时间由用户指定后再配置。
