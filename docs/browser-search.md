# 按需浏览器路径（实验性）

默认无需浏览器。需要小红书/点评动态页或用户登录态时再安装可选依赖；本轮当前环境尚未安装和在线验证。

```powershell
python -m pip install -e ".[browser]"
python -m playwright install chromium
.\china-search.ps1 login --platform xiaohongshu
.\china-search.ps1 search "合肥 周末约会" --platform xiaohongshu --provider browser
.\china-search.ps1 search "土耳其餐厅" --platform dianping --city 合肥 --provider browser
```

其他城市的点评查询应传平台实际 city ID，例如 `--city-id 数字`；不把地图或其他网站的 ID 混用。当前代码只内置合肥→110的映射，不默认上海。search 的浏览器结果只包含当前已加载的真实链接与标题，不保证排序/完整性；需要更多信息时单独 fetch 详情。

每个平台在 `%LOCALAPPDATA%\ChinaSearch\profiles\平台名`（非 Windows 使用用户数据目录）创建专用资料。程序不读取现有 Chrome 默认资料，不导出 Cookie。首次登录用可视窗口、用户手动完成；登录命令只确认关闭时保存了会话，不断言账号已登录。不要把整个资料目录提交或上传。

读取默认无头，可通过 `--headful` 查看页面。读完关闭浏览器上下文，不留常驻 HTTP/MCP 服务；网站仍可能拒绝无头或登录访问。遇 CAPTCHA、登录墙、403/429 则停止并返回状态，不循环重试、不处理验证码、不修改浏览器反检测设置。

浏览器模块只访问由用户问题选中的平台，限制主框架导航到同平台 HTTPS 域名；没有发表评论、点赞、发布、购买或密码自动填写接口。CDN子资源由正常浏览器加载，仍受宿主网络权限约束。专用 profile 同时只能被一个进程使用。

此模块依据 [Playwright 官方认证文档](https://playwright.dev/python/docs/auth) 设计，平台选择器仍需实际会话验证。`browser_error` 可能是浏览器未下载、资料占用或网络错误，不应直接当作平台封禁。需要线上验收后才能把 experimental 改为稳定支持。
