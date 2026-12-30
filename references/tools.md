# 工具选择与调用

随包 Python 通过本机 Edge 读取站点，会自己处理浏览器启动、排队、重试和清理。优先用它，再考虑直接调用 OpenCLI 或宿主网页工具。以下 OpenCLI 参数以本机 2.0.2 帮助为依据，换版本先运行相应 `--help`。

## 能力地图

| 任务 | 入口 | 需要进一步核实 |
| --- | --- | --- |
| 小红书发现/正文 | `search --platform xiaohongshu` / `fetch` | 发布日期、图片里的信息。`--latest` 只在首页候选里排序 |
| 知乎经验与观点 | `search --platform zhihu` / `fetch` | 问题页只含首屏回答，不代表全部观点 |
| 豆瓣书影音 | `search --platform douban` / `fetch` | 一次只查一类，搜索词里写明图书、电影或音乐。未登录很容易限流 |
| 贴吧讨论 | `search --platform tieba` / `fetch` | 只含前几楼，注意帖子年份 |
| B站搜索/简介 | `search --platform bilibili` / `fetch` | 默认没有字幕，也没有观看视频。结果可能不相关 |
| 点评商家搜索/详情 | `search --platform dianping --city` / `fetch` | 逐条评价另在可见页面读，评分和评价数不是评论内容 |
| 闲鱼、淘宝、京东商品 | `search --platform xianyu`、`taobao` 或 `jd` / `fetch` | 见 [购物与监控](shopping.md) |
| 同一商品跨平台比价 | `compare "型号 版本 容量"` | 规格、运费和优惠资格。闲鱼是二手挂牌价 |
| 携程机票/火车/酒店 | 本机 OpenCLI `ctrip` 对应只读命令或页面 | 适用日期、产品条件、库存和总价 |
| 携程游记正文 | `fetch` | 体验日期与当前产品规则不同 |
| 景点/门票 | `ctrip attraction` 发现 → 浏览器读具体产品页 | 列表评分不等于门票价格与库存 |
| 高德地点/附近/路线 | `search --platform amap` / `route` | Key、覆盖区域、同名地点、交通方式和时间口径 |

## 排序和偏好

默认按综合质量排序。用户明确提出时才加 `--sort`、`--seller`、`--min-price`、`--max-price` 或 `--promotions`。

- 每条结果的 `assessment` 写明依据。`commercial`、`cautions` 和 `suspicious` 要转告用户，说成“看起来像”，不要说成事实。
- `ranking.scope` 为 `candidates` 时，“最新”“最便宜”只代表这次读到的候选。
- `score` 只能在同一次搜索里比较，不要报给用户。

一次只运行一条站点命令。浏览器按顺序处理，同时发起多条只会排队。

## 读取失败时

先看 `status` 和 `errors[0].suggestion`：

- `login_required`、`verification_required`：请用户在 Edge 中完成，再重试一次。
- `rate_limited`：停止该站点，换其他来源。本机会暂停访问 3 分钟。
- `opencli_unavailable`：看 `reason_code`。`extension_not_connected` 表示 Edge 里的扩展没有启用。
- `opencli_timeout`：程序已经重试过，不要循环重试。
- `parser_changed`：站点可能改版，改用原页或其他来源。

`doctor` 会检查 OpenCLI 和浏览器连接。不要导出会话，也不要用无关站点的摘要代替站内内容。

## 携程：具体日期与条件

下面都是参数模板，替换为本次已确定的日期、代码和ID；不要复制示例当作真实搜索结果。

```text
opencli ctrip search 目的地 --trace off -f json
opencli ctrip flight-round 出发IATA 到达IATA --depart YYYY-MM-DD --return YYYY-MM-DD --limit 5 --trace off -f json
opencli ctrip train 出发站 到达站 --date YYYY-MM-DD --limit 5 --trace off -f json
opencli ctrip hotel-search 携程城市ID --checkin YYYY-MM-DD --checkout YYYY-MM-DD --limit 5 --trace off -f json
opencli ctrip hotel 酒店ID --trace off -f json
opencli ctrip attraction 携程城市ID --limit 5 --trace off -f json
```

`ctrip search` 只是目的地/地点联想；不是游记正文或票价。`attraction` 只是景点列表；没有日期、票种和可订条件不能当门票报价。若命令仅返回起价，进入页面核目标产品；入口可用不等于所有房型、交通方式或目的地都已在线验收。

## 高德与视频

地图先从已核实地点取GCJ-02坐标，再查询关键路段：

```text
<技能入口> route --origin 经度,纬度 --destination 经度,纬度 --mode walking
<技能入口> route --origin 经度,纬度 --destination 经度,纬度 --mode transit --city 合肥 --date YYYY-MM-DD --time HH:MM
```

高德参数与预计时间限制见 [地图接口说明](../docs/amap.md)，字段契约见 [CLI契约](../docs/cli-contract.md)。官方路线接口需要 `AMAP_API_KEY`；公交的城市不是携程城市ID。跨平台来源可用 `ingest` 整理，当前程序不自动合并不同平台的同一商家。
