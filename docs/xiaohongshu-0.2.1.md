# 小红书 0.2.1 修复与验收

2026-11-16。私有插件及 runtime_revision 为0.2.1，本地 Python/Skill 为0.5.1。

## 已确认的原因与证据

本机 OpenCLI 的 search 先进入 explore，寻找 #search-input，最多轮询50次，每次等待100毫秒。后续还会等待搜索导航及结果，再进行筛选和滚动。China Search 0.2.0 先执行这条命令，只有明确的 search_input_unavailable 才进入已验证可用的搜索页读取。外层默认35秒期限会截断整条命令。

修复前同一会话实测“合肥 书店”先花9250毫秒得到 search_input_unavailable，随后页面导航7531毫秒、提取407毫秒、清理453毫秒，总耗时17641毫秒并读到1条卡片。“合肥书店”的内置适配器则在16094毫秒后返回 opencli_error，未进入页面读取。

这确认了多余且不可靠的前置流程，以及出错时没有进入可用路径的问题。本轮没有再次复现报告中的两次35秒超时，无法确定那两次在 OpenCLI 内部的具体停留点。含空格的查询本次成功，未以更改搜索词作为修复手段。

## 改动

- 搜索直接进入已经实际验证的 search_result_ai 页面，保留原搜索词及该路由所需的编码。
- 导航命令12秒、提取命令4秒、结果等待命令8秒、清理命令5秒分别限时，总预算40秒含重试与预留清理时间。结果等待期间同时检查登录、验证、拒绝及明确空结果。
- 每次尝试使用独立的程序会话。超时的直接 CLI 子进程先终止并等待回收，再关闭该次浏览器会话。确认清理成功且有剩余预算时，最多重试一次。
- diagnostics 记录 request_id、query_hash、runtime_revision、参数、阶段耗时、PID、进程退出码和回收状态，以及有限的页面类别与卡片数。日志仅使用哈希与状态。stdout、stderr、完整页面、签名链接和浏览器资料均不写入诊断。
- timeout_stage 对应包装命令阶段。例如 navigation 表明执行 open 命令时达到期限，该命令包含桥接与导航，不能进一步声称一定是站点导航内部超时。
- original_query 和 effective_query 保留一致。最新排序继续返回 sort_unverified，详情是否读到正文单独报告。

## 实网对照

| 查询 | latest | 返回 | 卡片数 | 总耗时 |
| --- | --- | --- | --- | --- |
| 合肥 书店 | false | ok | 1 | 10109毫秒 |
| 合肥书店 | false | ok | 1 | 9000毫秒 |
| 合肥 书店 | true | partial、sort_unverified | 1 | 10031毫秒 |
| 合肥　书店，全角空格 | false | ok | 1 | 7985毫秒 |
| 合肥 咖啡 | false | ok | 1 | 8000毫秒 |

5次均为新建独立浏览器会话，直接子进程回收与会话清理得到确认。最后一条搜索返回的笔记详情另读到123字符正文，状态partial。新旧样本量有限且不是随机实验，只说明本轮表现。没有重启用户整套浏览器进行冷启动压力试验。

发布并重启私有隧道后，又通过实际 China Search 应用连接完成两次验收。“合肥 书店” limit=3 返回ok及3条卡片，阶段合计9171毫秒；同查询 latest=true 返回partial、sort_unverified及1条卡片，阶段合计10313毫秒。两次均为1次尝试，process_reaped和cleanup_succeeded均为true，返回结果未含xsec_token。status实际返回runtime_revision=0.2.1。

## 回归与复现

100项自动化测试通过。新回归覆盖一次重试、两次超时停止、总请求预算、清理失败不重试、等待时出现验证、空结果与未就绪的区别、浏览器锁释放、日志不含查询及签名，以及真实子进程的超时终止和回收。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests
```

在已连接的 ChatGPT 中调用实际 MCP 工具。

```json
{"platform":"xiaohongshu","query":"合肥 书店","limit":1,"latest":false}
```

查看 diagnostics.stages 的 phase、elapsed_ms、status、process_reaped，以及 cleanup_succeeded。失败时保留 diagnostic_id 和 timeout_stage。当前版本不能由少量成功查询保证未来不发生平台限制或网络超时。
