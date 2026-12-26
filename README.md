# China Search

在本机用你自己的 Edge 搜索小红书、知乎、豆瓣、贴吧、B 站、大众点评、携程、高德、闲鱼和淘宝，并直接阅读原文。

同一套功能有四个入口：本机网页、命令行、Codex 技能和 ChatGPT 私有插件。所有站点读取都是只读的。

当前版本 0.6.0，适用于 Windows 和 Microsoft Edge。

## 开始使用

先准备：

1. [Python 3.11 或更高版本](https://www.python.org/downloads/)。
2. [Node.js](https://nodejs.org/)，然后安装 OpenCLI。

   ```powershell
   npm install -g @jackwener/opencli@2.0.2
   ```

3. 在 Edge 中安装并启用 [OpenCLI Browser Bridge](https://opencli.info/docs/guide/browser-bridge.html)。

然后下载本项目：

```powershell
git clone https://github.com/iamchunhao618/china-search.git
```

双击文件夹里的 `start-china-search.cmd`。第一次会创建 Python 环境，需要联网，约一分钟，之后直接打开搜索页面。

页面右上角显示“Edge 已连接”就可以搜索。Edge 没有打开时，搜索会自动启动它。

使用高德时，把 `.env.example` 复制为 `.env`，填写 Web 服务类型的 `AMAP_API_KEY`。其他站点不需要 Key。

## 0.6.0 更新

- **检索更稳定。** 修复了多个 Edge 用户配置同时连接时搜索成批失败的问题。页面读取不再等待整页加载，Edge 没有运行时自动启动，同时到达的查询会排队。
- **新增站点。** 知乎、贴吧和豆瓣，其中豆瓣搜索尚未验证成功。
- **新增本机搜索页面。** 可以搜索多个站点、阅读原文、监控价格和查看记录。
- **一次查多个站点。** MCP 新增 `search_many`，会列出每个站点的结果和失败原因。
- **本机缓存。** 10 分钟内的相同查询直接返回。读取失败时可能显示 24 小时内的旧结果，并明确标记。
- **视频画面。** 可查看 B 站视频的预览画面，也可以分析本机视频文件。
- **ChatGPT 隧道自动重启。** 本机服务或隧道意外退出后会重新启动。

从旧版本更新后，ChatGPT 用户需要重启 `start-china-search-tunnel.cmd`，再在应用设置里点「刷新工具」。

## 页面能做什么

- **搜索。** 选择站点后逐个读取，先完成的先显示。没有选择站点时，会按问题自动选择。
- **阅读原文。** 点一条结果，右侧显示正文、评论和来源链接。也可以把一条链接直接粘贴到搜索框。
- **价格监控。** 记录闲鱼和淘宝的挂牌价样本，查看变化和低于目标价的商品。
- **搜索记录。** 重新打开最近的结果，不会再次访问站点。

页面只监听 `127.0.0.1`，其他设备和其他网站都不能调用。

## 站点支持

| 站点 | 搜索 | 原文 | 说明 |
| --- | --- | --- | --- |
| 小红书 | ✓ | 正文、最多 5 条可见评论 | 不读取图片里的文字 |
| 知乎 | ✓ | 问题的首屏回答、单个回答、专栏文章 | |
| 豆瓣 | 图书、影视或音乐 | 评分、简介、热门短评 | 未登录时限制很严，搜索尚未验证成功 |
| 贴吧 | ✓ | 主楼和前 10 楼左右 | |
| B 站 | ✓ | 简介、数据、分 P 和预览画面 | 不读取字幕 |
| 大众点评 | ✓，需要城市 | 商家信息 | 详情可能要求人工验证 |
| 携程 | 地点联想 | 游记正文 | 火车、机票、酒店候选见 MCP 工具 |
| 高德 | 地点和周边 | 路线 | 需要 Key |
| 闲鱼、淘宝 | ✓ | 商品信息 | 通常需要先登录 |

登录和验证由你在 Edge 中完成，程序不保存密码，也不处理验证码。以前为什么经常失败、现在怎么处理、每个站点的实测耗时，见 [读取稳定性](docs/reliability.md)。

### 已知限制

- 豆瓣未登录时很容易被限流，闲鱼需要先登录，淘宝在 0.6.0 中没有重新实测。
- 站点改版后可能读不到内容，会返回 `parser_changed`。
- 微博、抖音、微信公众号、京东和什么值得买试过但读不到内容，没有接入。

## 命令行

```powershell
.\china-search.ps1 doctor
.\china-search.ps1 ui
.\china-search.ps1 search "机械键盘 入门" --platform zhihu
.\china-search.ps1 search "粤菜" --platform dianping --city "合肥"
.\china-search.ps1 search "江西菜" --platform amap --city "合肥" --near "中国科学技术大学东校区" --types 050000
.\china-search.ps1 fetch "https://www.bilibili.com/video/BV16v411B7Lb/"
.\china-search.ps1 analyze-video "C:\Videos\demo.mp4"
.\china-search.ps1 clear-cache
```

`analyze-video` 需要 FFmpeg，默认会把取样画面发送给你配置的视觉模型服务商，也可以改用本地模型，见 [本机视频分析](docs/local-video.md)。

需要指定解释器时设置 `CHINA_SEARCH_PYTHON`。完整参数、字段和退出码见 [命令契约](docs/cli-contract.md)，地图参数见 [高德搜索](docs/amap.md)。

## 在 Codex 和 ChatGPT 中使用

- **Codex。** 把发布包解压到项目的 `.agents\skills\`，然后用 `$china-search` 提问。场景策略见 [SKILL.md](SKILL.md)。
- **ChatGPT。** 通过 OpenAI 的私有隧道调用本机工具，见 [私有插件](docs/private-plugin.md)。
- **其他 MCP 客户端。** 用 stdio 启动 `scripts/china_search_mcp.py`。

可以这样提问：

- 「周六 4 个人从科大东区出发，人均 100，找适合聊天的餐馆，对比点评评价和公交时间。」
- 「下个月从合肥去南京玩两天，比较火车和住宿，再看看知乎和小红书上的建议。」
- 「入门机械键盘怎么选？对比知乎、贴吧和 B 站的说法。」

## 设置和数据

`.env` 的可用设置都写在 `.env.example` 里。搜索缓存和价格历史保存在 `local-output/`，搜索记录最多保留 30 天，可在页面或用 `clear-cache` 清空。清空不影响价格监控。

## 开发

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests
.\.venv\Scripts\python.exe -X utf8 scripts\build_release.py
```

测试只用合成数据，不访问站点。发布脚本生成带 SHA-256 的 ZIP，不包含 `.env`。

其他说明：[商品与监控](docs/marketplaces.md)、[本机视频分析](docs/local-video.md)、[专用浏览器](docs/browser-search.md)、[早期可行性研究](docs/china-search-feasibility.md)。
