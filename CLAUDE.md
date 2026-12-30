# China Search

这是一个在本机运行的中文平台检索项目。Python、Codex Skill 和私有 ChatGPT 插件共用同一份源码，OpenCLI 通过已授权的 Edge Browser Bridge 读取站点页面。请从仓库根目录工作，修改前用 `git status --short --branch` 检查已有改动。

当前交接任务是定位并修复小红书搜索超时。执行任务时先读 [排查提示词和复现脚本](docs/claude-xhs-prompt.md)，再对照 [0.2.1 修复与验收记录](docs/xiaohongshu-0.2.1.md)。先前联网样本通过只是历史结果。新的报告尚缺实际失败输出，需要重新定位。

## 代码入口

| 文件 | 职责 |
| --- | --- |
| [service.py](src/china_search/service.py) | 网页、命令行和 MCP 共用的入口：缓存、排队、站点冷却、错误结构和签名链接脱敏 |
| [pages.py](src/china_search/pages.py) | 页面读取核心：导航、等待可读内容、识别登录和验证、重试、清理标签页 |
| [ranking.py](src/china_search/ranking.py) | 相关度、排序、偏好解析和结果说明。[content_quality.py](src/china_search/content_quality.py) 判断内容和推广，[goods_quality.py](src/china_search/goods_quality.py) 判断商品和卖家，[ratings.py](src/china_search/ratings.py) 处理评分 |
| [marketplace.py](src/china_search/marketplace.py) | 闲鱼、淘宝和京东的读取脚本与字段整理，[prices.py](src/china_search/prices.py) 保存价格监控 |
| [bridge.py](src/china_search/bridge.py) | 检查浏览器连接，必要时启动 Edge |
| [xiaohongshu.py](src/china_search/xiaohongshu.py)、`zhihu.py`、`douban.py`、`tieba.py`、`bilibili.py` | 各站点的读取脚本和字段整理 |
| [opencli.py](src/china_search/opencli.py) | 查找 OpenCLI 入口、运行子进程、解析错误和记录诊断 |
| [web.py](src/china_search/web.py)、[webui](src/china_search/webui/index.html) | 本机搜索页面 |
| [mcp_server.py](src/china_search/mcp_server.py) | MCP 工具定义 |
| [china_search_mcp.py](scripts/china_search_mcp.py) | 本地 MCP 启动入口，支持 stdio 和回环 HTTP |
| [private_plugin.py](scripts/private_plugin.py) | 私有 ChatGPT 插件打包和本机隧道生命周期 |

桌面 CLI 的 `search --platform xiaohongshu` 可能返回 `handoff_required`，表示交给宿主继续搜索。复现本工单请调用 MCP 的 `search`。

## 验证命令

Windows 使用项目自带的 Python 虚拟环境。

```powershell
& .\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -p 'test_xiaohongshu.py' -v
& .\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests
```

如果 Python 或 MCP 依赖缺失，按 [pyproject.toml](pyproject.toml) 核对 Python 3.11+ 和 `.[mcp]`。联网验收在用户授权的 Edge 中少量串行执行。遇登录、验证码、限流或拒绝访问，记录状态并停止该站点路径。

只保留脱敏诊断。不要读取或输出与排查无关的 `.env` 值、Cookie、Token、完整签名链接、浏览器资料或页面原始日志。需要保留临时结果时放入已忽略的 `local-output/`。用户授权当前工单为本地修复和验证，推送、发布和更新已部署插件需另有请求。
