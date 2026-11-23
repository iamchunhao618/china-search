# 高德地点搜索与路线时间

本版本接入高德 Web 服务 v3 的关键字搜索、周边搜索，以及步行、公交、驾车路线，使用 HTTPS 和 JSON。单次城市搜索发一个请求，先解析地标再查周边最多发两个请求。默认只取第一页，最多十条结果。路线查询使用已核实的坐标，每次一个请求。

## 配置

在高德开放平台创建应用，添加「Web 服务」类型的 Key。**0.4.1起优先使用本地 `.env` 文件**：将随包 `.env.example` 复制为同目录的 `.env`，在这一行的等号后粘贴Key：

```dotenv
AMAP_API_KEY=
```

源码项目可直接填写项目根目录的 `.env`；安装后的skill可填写 `SKILL.md` 同目录的 `.env`。当前工作目录也支持 `.env`，适合在不同项目使用各自配置。读取优先级为：当前工作目录 `.env` → skill/源码根目录 `.env` → 系统环境变量；非空值优先，空值回退。不向上搜索其他父目录。

每次命令或Python API查询都会重新读取文件，修改后下一次调用生效，无需重启Codex或终端。文件保存为UTF-8（支持BOM），允许单/双引号和行尾注释；内容按字面值读取，不执行命令或展开变量。另可配置 `TAVILY_API_KEY`，仍只在显式选择Tavily时调用。

运行 `doctor` 查看 `amap_key_configured` 和 `configuration.sources.AMAP_API_KEY`，只报告是否配置与来源路径，不显示Key；是否有效仍需实际查询验证。发布ZIP只包含空白 `.env.example`，不包含实际 `.env`；解压升级保留原Key文件。已有文件不需要重新复制。

Key 只发给 `restapi.amap.com`，结果和异常信息会省略认证信息。按账户权限及实际配额使用 API。配置说明以高德控制台为准。[创建 Key](https://lbs.amap.com/api/webservice/guide/create-project/get-key) · [搜索 API](https://lbs.amap.com/api/webservice/guide/api/search)

## 查询

```powershell
.\china-search.ps1 search '中国科学技术大学' --platform amap --city '合肥'
.\china-search.ps1 search '江西菜' --platform amap --city '合肥' --near '中国科学技术大学东校区' --radius 3000 --types 050000
.\china-search.ps1 search '江西菜' --platform amap --location '117.267,31.836' --radius 2000 --types 050000
```

最后一行的坐标仅演示格式。实际使用应复制已核对的地点坐标。

城市可填中文名或高德 adcode。未指定坐标时必须指定城市。坐标为 GCJ-02，经度在前，最多六位小数。半径为 1–50000 米。`--near` 和 `--location` 二选一。`--types 050000` 表示餐饮服务，高德分类码为六位数字，多个分类用 `|` 分隔。

地标匹配多个地点时返回 `ambiguous_location` 和候选列表，CLI 退出 3。根据用户校区或地址选择后，以具体坐标重查。未找到中心时返回 `no_match`。缺 Key 或 Key 配置有误时返回 `configuration_required`，额度或频率受限时返回 `rate_limited`。

结果的 `platform` 为 `amap`、`retrieval_method` 为 `amap_api`。地点名称、地址、地区、GCJ-02 坐标、可选距离和评分保留高德来源。API 未返回的值保持未知。距离排序仅对这次返回的候选有效，结果不保证覆盖范围内全部商家。距离为中心点直线距离，不能换算为步行时间。高德的评分、人均参考与大众点评评分分别使用。

## 路线查询（0.4.0）

```powershell
.\china-search.ps1 route --origin '117.267,31.836' --destination '117.28,31.85' --mode walking
.\china-search.ps1 route --origin '117.267,31.836' --destination '117.28,31.85' --mode driving
.\china-search.ps1 route --origin '117.267,31.836' --destination '117.28,31.85' --mode transit --city '合肥'
```

这些坐标只演示格式。实际使用先核对具体出入口、分店/校区，再复制地点的 GCJ-02 坐标。`route` 不会自动搜地名，不使用直线距离推算耗时。

公交可成对提供 `--date YYYY-MM-DD --time HH:MM`，按起点当地时间筛选方案；跨城公交另传 `--destination-city`（城市名或高德 citycode）。步行/驾车不接受计划出发时间，避免将当前估时误标为未来预测。`--limit` 为1–3，保留API返回顺序，不表示全局最优。

结果在顶层 `routes`，`items` 为空。每个方案包含 `mode`、`distance_m`、`duration_s`、`duration_kind=estimated`，以及可选的公交票价、步行距离、公交分段候选线路和驾车道路收费；缺失值为 null。公交同一分段的多条线路可能是备选，不串成虚构换乘链。来源在 `source`，含不带Key的接口地址、方式与实际读取时间；起终点和查询条件在 `request`。无路线返回 `no_match`；格式错误返回 `provider_error`，不能混为无匹配。

预计耗时不包括游玩、用餐、排队及额外缓冲；驾车估时也不保证未来日期的拥堵情况。API返回公交方案不保证某天实际运营或车票库存，需要时另查运营方。现有接口主要用于国内出行，不能默认支持境外路线。本轮仍缺本机Key，路线通过模拟API验证，真实联网验收待配置。[官方路线文档](https://lbs.amap.com/api/webservice/guide/api/direction)
