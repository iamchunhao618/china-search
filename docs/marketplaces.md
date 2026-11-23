# 闲鱼、淘宝及价格监控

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
