# China Search 私有网页版插件

网页版通过 OpenAI Secure MCP Tunnel 调用本机 China Search。OpenCLI、Edge 登录态及高德 Key 在本机使用。平台工具用于检索，价格监控工具保存本地定义和历史样本。工具覆盖小红书、知乎、豆瓣、贴吧、B 站、大众点评、携程、高德、闲鱼和淘宝。

## 第一次连接

1. 在 OpenAI Platform 的 [Tunnels](https://platform.openai.com/settings/organization/tunnels) 创建或选用一个隧道，关联自己使用的 ChatGPT 工作区。创建需要 `Tunnels Read + Manage`，使用需要 `Tunnels Read + Use`。在 [Runtime API keys](https://platform.openai.com/settings/organization/api-keys) 创建对应的受限运行 Key。
2. 在项目根目录 `.env` 填写 `CONTROL_PLANE_TUNNEL_ID` 和 `CONTROL_PLANE_API_KEY`。实际 Key 留在 `.env`。原来的 `AMAP_API_KEY` 同样从此文件读取。
3. 启动下方的本机桥接命令，并保持 Edge 的 OpenCLI Browser Bridge 已连接。隧道日志需要显示健康和就绪，退出该终端会结束本机服务。本机服务或隧道意外退出时，启动器会自动重启它。
4. 在 [ChatGPT 插件页](https://chatgpt.com/plugins) 选择新增自定义 MCP 服务，连接方式选 Tunnel，选择刚才的隧道。个人使用时保持插件私有。安装后开新 Work 对话，选中该插件并请它运行 `status`。再让它查一条明确的实际内容，验证网页到本机的链路。

账号及工作区的入口与权限以实际页面为准。若工作区不提供 Tunnel 或自定义 MCP 入口，先保留本地结果和发布包。 [官方隧道指南](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels) · [连接与测试](https://developers.openai.com/plugins/deploy/connect-chatgpt)

## Windows 本机启动

在项目目录双击 `start-china-search-tunnel.cmd` 并保持窗口打开。也可以从 PowerShell 运行同一启动命令。

```powershell
.\.venv\Scripts\python.exe -X utf8 .\scripts\private_plugin.py run
```

首次从源码运行时，用 Python 3.11+ 建立 `.venv`，在其中安装 `.[mcp]`，并将 [官方 tunnel-client](https://github.com/openai/tunnel-client/releases/latest) 解压到项目的 `local-output/tunnel-client`。也可用 `--tunnel-client` 指定可执行文件路径。启动器先检查本机 MCP 响应，再连接隧道。MCP 服务和隧道健康接口都监听本机回环地址。

## 插件 ZIP

`china-search-private-0.3.0-workflow.zip` 是带插件清单的工作流包，适合检视或单独安装策略。需要将策略和工具合为一个私有插件时，先在 ChatGPT 完成上述 MCP 连接，再从该连接详情取已注册 App ID。构建器接受实际 `asdk_app_...` 或页面里的 `plugin_asdk_app_...` 标识。

```powershell
.\.venv\Scripts\python.exe -X utf8 .\scripts\private_plugin.py build --app-id '已注册的 App ID'
```

在允许上传私有插件的 ChatGPT 工作区上传生成的 `-connected.zip`。同一个已连接的 App ID 写入 `.app.json`。两种 ZIP 均只打包清单和技能参考，账户配置保留在本机。只接工具时可以直接使用第 4 步创建的私有 MCP 插件。

## 本机验收

13 个工具可通过 MCP stdio 与回环 HTTP 发现。调用 `status` 可检查运行版本 `runtime_revision`。从项目目录运行回归测试。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests
```

### 0.1.1 结果契约

- 携程预订查询按北京时间拒绝过去日期。原先可能返回候选的 2020 年日期现返回 `invalid_input`，且不调用上游。
- 携程候选从 `items` 读取，兼容保留 `observed_rows`。两处的旧报价与座席字段留空，列表显示值移到 `display_price`。`query_context` 只证明发送的日期，`effective_dates=null` 和 `availability_verified=false` 表示页面有效日期、库存和报价仍待产品页确认。
- 跨夜航班的 `+1天` 从机场字段分离为 `arrival_day_offset=1`。机场缺失时留空。往返查询只确认去程候选，回程与完整组合价保持待核。
- 晚间车次支持 `departure_after` 和 `departure_before`。当前 OpenCLI 最多提供 50 条候选，没有上游时段或分页入口。筛选为空时检查 `time_window_coverage_unverified`，不能据此推断无车。
- 高德 `ambiguous_location` 的候选移至 `location_candidates`，`items` 只放实际搜索结果。点评平台验证继续停止在详情页，已有搜索结果按卡片引用。携程详情遇非公网 DNS 继续阻止访问，并返回脱敏的拦截阶段与原因。

### 0.1.2 大众点评已打开详情页

手动完成大众点评验证后，在连接 OpenCLI 的 Edge 里选中商家详情页。向 ChatGPT 说明“读取我在 Edge 已打开的大众点评详情”，并提供该商家链接。私有工具调用 `fetch(url, from_open_tab=true)` 读取同一家店的可见字段。用 Edge 浏览 ChatGPT 时，可在另一设备或应用里发送请求，避免切走选中的详情页。

工具校验当前页面域名和商家 ID，读取完后解除绑定，保留用户标签。店铺不匹配、页面仍需验证或没有可识别的详情时返回对应状态。支持的字段取决于页面展示，评价数与逐条评论分别标注。

### 0.2.0 商品与价格历史

支持闲鱼和淘宝 search/fetch，并新增 price_watch、price_sample、price_history。后三项的定义和样本保存在本机，定时调度和通知由宿主执行。接入依据、命令和限制见 [商品与监控](marketplaces.md)。

### 0.2.1 小红书等待与清理

小红书直接读取站内搜索页，导航、结果等待、提取和清理分别计时。每个请求使用独立会话，只有超时或明确的短暂故障且清理确认成功时才重试一次。总等待预算为40秒，包含重试和预留清理时间。详细证据、命令与边界见 [小红书修复记录](xiaohongshu-0.2.1.md)。

### 0.2.4 小红书评论

`fetch` 从同一个笔记页面读取正文和最多 3 条可见的一级文字评论。评论正文、显示日期和作者在 `reviews`，取得样本时 `reviews_status=partial`。未观察到可读评论时保留笔记正文，评论字段保持空值。遇到登录、验证或拒绝时返回对应状态。搜索后尽快读取详情以复用本机缓存的笔记访问链接。

### 0.2.6 B 站画面取样

`bilibili_video_frames` 接受 B 站视频原链接，保留链接里的分 P。可指定最多 4 个时间点，省略时取片头、中间和片尾附近。工具返回 B 站官方进度条预览图的 JPEG 原生图片块和实际帧时间。相近的请求时间可能命中同一张图。依据画面解读可见内容，音轨、逐帧动作和采样间隔内的内容保持未知。

在 ChatGPT 的预览卡片中点击「让 ChatGPT 分析画面」，可把这些图片添加到当前对话供后续分析。更新连接时在 China Search 应用设置点击「刷新工具」。

### 0.2.7 本机视频文字报告

local_video_report 接受本机 analyze-video 完成后给出的报告 ID，只返回摘要、取样覆盖和代表章节。完整逐帧记录保存在本机。 [安装与使用](local-video.md)

### 0.3.0 稳定性与新站点

- `search` 新增知乎、豆瓣和贴吧，`fetch` 可读对应原文。B 站搜索改为直接读取站内页面。
- 新增 `search_many`，一次查多个站点。`coverage` 列出每个站点的结果，时间不够时未查的站点在 `remaining_platforms`。
- 同时到达的请求会排队，最多 25 秒。Edge 没有运行时自动启动。
- 多个 Edge 用户配置同时连着 OpenCLI 时，固定使用上次成功的那个。
- 10 分钟内的相同查询直接返回。读取失败时可能返回 24 小时内的旧结果，标记 `cache.stale=true`。
- 限流后暂停访问该站点 180 秒，人工验证后暂停 30 秒。
- 启动器会重启退出的本机服务或隧道。连续 5 次启动后很快退出才停止，并提示检查配置。

原理、实测耗时和限制见 [读取稳定性](reliability.md)。更新后需要重启 `start-china-search-tunnel.cmd`，再在 ChatGPT 的应用设置里点「刷新工具」。
