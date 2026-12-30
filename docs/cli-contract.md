# 命令与数据契约

在项目根目录使用 `.\china-search.ps1 ...`；其他环境使用已安装依赖的 Python 3.11+。也可 `python -m pip install -e .` 后使用 `china-search` 命令。

| 命令 | 执行内容 | 会否联网 |
| --- | --- | --- |
| `ui` | 在本机启动搜索页面并打开浏览器，`--port` 换端口，`--no-open` 不自动打开 | 只监听 127.0.0.1 |
| `clear-cache` | 清空本机搜索记录和缓存，不影响价格监控 | 不会 |
| `doctor` | 输出解释器/依赖版本、浏览器连接、Key 是否配置及配置来源 | 不会 |
| `plan "查询" --platform auto` | 生成站点查询计划，无真实结果 | 不会 |
| `search "查询" --platform zhihu` | 用本机 Edge 搜索。支持 xiaohongshu、zhihu、douban、tieba、bilibili、ctrip、xianyu、taobao、jd | 会，OpenCLI 不可用时交接 |
| `search "查询" --platform dianping --city 合肥` | 同上，大众点评需要城市 | 会，OpenCLI 不可用时交接 |
| `compare "型号 版本 容量"` | 在京东、淘宝和闲鱼比较同一商品的可信价格，`--platform` 可重复 | 会，每个平台一次搜索 |
| `search "关键词" --platform amap --city 合肥` | 高德官方 API 的城市地点搜索 | 会，需要 AMAP_API_KEY |
| `search "江西菜" --platform amap --city 合肥 --near "中国科学技术大学东校区" --types 050000` | 先解析中心地标，再查询半径内地点 | 会，最多两次请求 |
| `search "江西菜" --platform amap --location "经度,纬度" --radius 3000` | 按指定 GCJ-02 坐标查询周边 | 会，一次请求 |
| `route --origin "经度,纬度" --destination "经度,纬度" --mode walking` | 高德步行路线距离和预计时间 | 会，一次请求，需要 AMAP_API_KEY |
| `route --origin "经度,纬度" --destination "经度,纬度" --mode transit --city 合肥` | 高德公交方案，可成对传 --date/--time | 会，一次请求 |
| `route --origin "经度,纬度" --destination "经度,纬度" --mode driving` | 查询时的驾车路线估时 | 会，一次请求；不预测未来出发时刻 |
| `search "查询" --platform dianping --city-id 110 --provider opencli` | 指定 OpenCLI 站内搜索 | 会 |
| `search "查询" --provider native` | 交给宿主原生搜索，返回 handoff_required | 不会 |
| `search "查询" --provider tavily` | 显式调用 Tavily Basic Search，可能消耗额度 | 会，需要 TAVILY_API_KEY |
| `search "查询" --provider browser` | 在平台专用浏览器资料中读取已加载搜索链接 | 会，实验性 |
| `fetch "HTTPS平台URL"` | 小红书、知乎、豆瓣、贴吧、大众点评商家、B 站 BV 视频、携程游记和商品用本机 Edge，其他 URL 走公开 HTTP | 会 |
| `fetch "URL" --backend opencli` | 显式用 OpenCLI 读取上述三类详情 | 会 |
| `fetch "URL" --backend http` | 经 HTTP 读取公开 HTML、保守解析 | 会 |
| `fetch "URL" --backend browser` | 用专用 Chromium 读取动态页面 | 会，实验性 |
| `extract "URL" --html-file page.html` | 解析调用者保存的真实 HTML | 不会 |
| `ingest --input results.json` | 规范化调用者/宿主给出的字段、验证域名、去重 | 不会，不独立核实内容 |
| `transcript "B站URL" --input captions.vtt` | 导入用户提供的 SRT/VTT/B站 JSON 字幕 | 不会，不下载视频 |
| `login --platform xiaohongshu` | 用户在专用可视浏览器中人工登录 | 会，需要交互终端 |

0.4.1自动读取本地 `.env`：当前工作目录优先，skill/源码根目录其次，之后兼容系统环境变量；空值回退。每次调用重新读文件，支持 `AMAP_API_KEY` 和 `TAVILY_API_KEY`。`doctor.configuration` 只报告候选文件和实际来源，不报告Key值。release只含空白 `.env.example`，不覆盖用户 `.env`。配置示例见 [地图配置](amap.md)。

平台参数使用 `xiaohongshu`、`zhihu`、`douban`、`tieba`、`bilibili`、`dianping`、`ctrip`、`xianyu`、`taobao`、`jd`；plan/search 还可用 auto/all，但它们只生成计划，实时搜索需要指定一个平台。

实时搜索会复用 10 分钟内的相同结果，`cache.age_s` 是读取后经过的秒数，`--refresh` 强制重新读取。读取失败且 24 小时内有旧结果时返回旧结果，标记 `cache.stale=true`，失败原因在 `errors`。详见 [读取稳定性](reliability.md)。

`search` 的偏好参数为 `--sort`、`--seller`、`--min-price`、`--max-price` 和 `--promotions`，`--latest` 等同于 `--sort latest`。每个平台支持的值见 [结果怎么排序](ranking.md)，不支持的组合返回 `invalid_input`。

排序信息放在两处：

- 顶层 `ranking`：`sort`、`scope`（`site` 为全站排序，`candidates` 为候选内排序）、`candidates` 候选数、`read_in_full` 打开正文数、`filtered_out`、`understood_from_query`。
- 每条结果的 `site_rank` 和 `assessment`：`score`、`level`、`relevance`、`reasons`、`cautions`。按情况还有 `commercial`、`commercial_signs`、`suspicious`、`variant`、`seller_type` 和 `adjusted_rating`。

`score` 只用于同一次搜索内比较。0.7.0 起，小红书结果不再包含 `requested_sort`、`applied_sort`、`sort_verified`、`original_query` 和 `effective_query`，改用 `ranking` 和 `query`。

`compare` 的 `markets` 列出每个平台的 `min`、`median`、`max`、`sample_size`、`excluded`、`lowest` 和失败原因，`items` 是计入比较的商品。

默认 limit=3（上限10），正文上限12000字符，评论上限5条（可用 --comment-limit 0 禁用）。不自动翻页，不主动多次刷新。

search 另支持 `--platform amap` 或 `--provider amap`。地标和坐标仅在高德搜索中生效。同名地标返回 `ambiguous_location` 和中心点候选，退出码 3。高德结果为 `platform=amap`、`retrieval_method=amap_api`，与点评结果分开保留来源。其他参数详见 [高德搜索](amap.md)。

`route` 的方案在顶层 `routes`，普通内容 `items` 为空；来源与读取时间在 `source`，已核实的GCJ-02起终点及交通方式在 `request`。距离单位米，`duration_s` 单位秒，均为路线接口返回值；缺失值为 null。公交支持起点 `--city`、跨城终点 `--destination-city` 以及成对的 `--date YYYY-MM-DD --time HH:MM`，计划时间按起点当地时间解释。步行/驾车不接受这些公交专用参数。保留API方案顺序，最多返回3项，空方案为 `no_match`。Python 入口为 `china_search.route(origin, destination, mode=..., city=...)`。

0.4.0 的多平台场景编排位于 Skill 和按需加载的 references，Agent负责实际执行与核实，`plan`仍是原有的单平台/多站点查询计划。携程机酒票价可通过宿主 OpenCLI 或 MCP 工具查询，命令行 `search` 未封装。

退出码：0=代码正常返回（仍要读 status，partial 不是数据完整），2=输入错误，3=需要依赖/配置/网络/权限或解析失败，20=等待 Agent 执行原生搜索，130=用户取消。`plan_only` 是计划；`session_saved_unverified` 不证明登录成功。

输入示例（字段值是结构示意，不是假装已完成的查询）：

```json
{
  "query": "用户原问题",
  "results": [
    {
      "url": "https://www.bilibili.com/video/BV14k4y1G7bW/",
      "title": "原始搜索结果的标题",
      "snippet": "原始搜索摘要",
      "body_text": null,
      "captured_at": null
    }
  ]
}
```

captured_at 只填实际抓取时间，使用带时区 ISO 格式；未知不填。纯日期/未注明时区的发布时间保存在 published_at_raw，不捏造规范化时间。retrieved_at 是这次处理时间，不代表原页内容新鲜。

输出区分 snippet、description、body_text、reviews、transcript；指标含 raw/value/approximate；每个非空关键字段有 field_provenance。缺失值保持 null，任何正文总结由 Agent 完成，脚本不调用语言模型。

OpenCLI 结果的来源标记为 `opencli`。大众点评评分和人均在 `facts`，评价数取自 OpenCLI 的规范化值，原页是否为约数未知。搜索卡片和详情均不导入逐条评价。B 站支持 `?p=N` 的分集元数据，字幕留空。携程读取的是对应游记的可见文章容器。登录、验证、拒绝、超时或解析失败会返回对应状态，自动模式只在 OpenCLI 缺失或连接不可用时降级。

同平台依据规范 URL 去重，保留 BV 分P及携程资源类型；跨平台商家实体由 Agent 核实，当前程序不自动合并。原始小红书 URL 保留必要 xsec_token，规范 URL 不保留该参数。不要把包含访问参数的输出公开分享；API Key 和账户状态不会主动写入输出。

公开 HTTP 只接受四平台及指定短链域名的标准 HTTPS URL。它拒绝 URL 账户凭据、私网解析和跨平台重定向，开启 TLS 验证，最多三个重定向，响应最多 2 MB，单次请求 15 秒。DNS 检查和 HTTP 连接由系统分别进行。OpenCLI 使用浏览器的 HTTPS 连接，仅对上表的具体详情类型启用。两条路径遇登录、验证或明确拒绝都会停止。

依赖参考（核查于2026-11-01）：[HTTPX](https://www.python-httpx.org/quickstart/)、[Tavily Search](https://docs.tavily.com/documentation/api-reference/endpoint/search)。
