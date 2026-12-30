# 私有 MCP 工具

商品搜索可用 search(platform="xianyu"、"taobao" 或 "jd")，商品详情用官方链接调用 fetch。价格在 facts.display_price，包含来源、币种及规格/运费核实状态。同一商品跨平台比价用 compare_products，query 写明型号、版本和容量，markets 是每个平台可信价格的最低、中位和最高值。

结果默认按综合质量排序。用户明确提出时才传 sort、seller、min_price、max_price 或 promotions。每条结果的 assessment 写明依据，其中 commercial、cautions 和 suspicious 要转告用户，说成“看起来像”，不要说成事实。ranking.scope 为 candidates 时，“最新”“最便宜”只代表这次读到的候选。

price_watch 的 create 保存监控定义，query 与 url 二选一。required_terms、excluded_terms、价格界限及 city 用于限定样本。list 查看已有监控，pause/resume 控制是否允许后续采样。

price_sample(watch_id) 读取一批候选并保存本地记录，重复调用遵守最小间隔。price_history(watch_id) 读取实际采集的历史和失败缺口。它们与定时任务的配合见 [购物与监控](shopping.md)。监控定义与采样会写本地数据库，工具声明中标记为本地写操作。

- 用户没有指定站点时先用 `search_many`。它逐个查询站点，`coverage` 是每个站点的状态，失败的站点不能说成没有结果。有 `remaining_platforms` 时再调用一次。
- 结果带 `cache` 时说明读取时间。`cache.stale=true` 表示这次读取失败，返回的是旧结果，要告诉用户。
- `status` 检查本机 OpenCLI、浏览器连接、高德 Key 配置状态及 `runtime_revision`。工具调用离线时请用户检查本机桥接进程。
- 小红书搜索返回 `diagnostics`，包含请求 ID、查询哈希、各阶段耗时、尝试次数与清理状态。错误的 `timeout_stage` 是当前包装命令所处阶段，具体桥接或导航内部原因仍须依据证据判断。清理失败时停止该路径，保留错误供诊断。
- `search` 按 `platform` 选择 `xiaohongshu`、`zhihu`、`douban`、`tieba`、`bilibili`、`dianping`、`ctrip`、`amap`、`xianyu`、`taobao`、`jd`。豆瓣一次只查一类，搜索词里写明图书、电影或音乐。点评传 `city`。高德接受精确地标、GCJ-02 坐标及可选 `poi_types`。遇 `ambiguous_location` 时先用 `location_candidates` 选定中心，再查周边，`limit` 针对周边结果。日期缺少年份时保留原文。
- `fetch` 用搜索结果的规范 URL 打开原帖、分店、游记或视频。小红书签名链接由本机短期保留，搜索后尽快读取。点评遇验证时可引用已有 `card_only` 卡片并给出原页链接。用户手动完成验证并明确要求读取当前详情后，用同一商家 URL 调用 `fetch(from_open_tab=true)`，请用户把该页保持为已连接 Edge 中选中的标签。读到的详情标记 `visible_shop_detail`，逐条评价仍须单独核实。携程若出现 `dns_non_public_address`，可请用户手动打开官方链接。
- `amap_route` 传已核对的起终点 GCJ-02 `经度,纬度`。公交使用 `city`，可配对提供 `departure_date` 和 `departure_time`。区分直线距离与路线耗时。
- `ctrip_train` 支持 `departure_after` 与 `departure_before`，格式 HH:MM，包含边界。晚间回程需用用户要求的时段查询。结果只覆盖有限批次，时段内没有候选时标注“未核实晚间回程”。
- `ctrip_flight_round` 用已核对的 IATA 代码和去返日期。只有 `outbound` 时，将 `inbound` 和整组报价留为待核。`arrival_day_offset` 单独标记跨日。
- `ctrip_hotels` 用携程城市 ID 与入住、离店日期。先用 `search` 的 `ctrip` 找城市 ID。门票库存、适用日期和房型条件需要具体产品页。

携程统一从 `items` 取候选。预约工具按北京时间拒绝过去日期。`query_context` 是请求条件，`effective_dates` 是经验证实际生效的日期。`display_price` 是页面展示值，价格口径未知或 `availability_verified=false` 时，不把展示值写成可订报价。先读 `reason_codes` 再解释 `partial`、`no_match` 或 `results_unverified`。

引用 `canonical_url`、工具实际返回的源链接和读取时间。若读取要求验证或登录，保留该缺口。并发查询会自动排队。返回 `busy` 时等当前请求结束再试一次。返回 `rate_limited` 时换其他来源，不要重试该站点。
