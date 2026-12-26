# 给 Claude Code 的小红书超时修复提示词

从下方引用块复制提示词。复现时使用本文件后面的命令。

> 请在当前 China Search 项目里，定位并尽量修复小红书搜索超时。先读仓库根目录的 `CLAUDE.md`、本文件的复现步骤和 `docs/xiaohongshu-0.2.1.md`。我最近反馈测试仍无法正常进行，但这次失败的具体入口和报错还没有记录。以你从当前环境拿到的证据为准。
>
> 当前桌面版是 0.5.1，私有插件运行版本是 0.2.1。0.2.1 已绕开 OpenCLI 内置搜索在探索页等待搜索框的流程，改为读取已有证据的站内搜索页，并加了分阶段计时和一次受限重试。上一轮测试通过并不能解释这次失败。
>
> 先跑聚焦测试和本文件里的本地 MCP 复现脚本，按顺序检查工具能否启动、Bridge 是否在线、普通搜索在哪一步失败。首个真实查询用“合肥 书店”，`limit=1`、`latest=false`。如允许继续，再用“合肥书店”做一次对照，保留查询原文。若本地 MCP 搜索正常、平时使用的入口仍失败，继续核对该入口的实际版本、连接和请求是否到达本机。避免扩大联网测试次数。
>
> 结合 `diagnostics.stages`、`timeout_stage`、子进程回收和会话清理证据，定位在进程启动、Bridge、导航、结果等待、卡片解析、清理还是请求传输。字段标为 `navigation` 只证明是在执行包装层的 `open` 命令时失败，这一步内部可能还包括连接、加载和取页面状态。检查证据后再做小范围改动。只延长全局超时、删除空格、循环重试或把等待失败返回成无结果，都不能作为修复。
>
> 保留页面登录、验证和限流检测。出现这些状态时停下本路径，保留结构化错误，不自动重试。超时重试必须有剩余预算，且上次进程与独立浏览器会话的清理结果可核实。避免写出凭据、签名链接和原始日志。最新排序和笔记正文属于独立验收项，保持现有明确标记。
>
> 找到能够解释现象的代码问题后，完成本地修复，补一项针对该失败的回归，跑聚焦测试和全量测试，并在平台允许时通过 MCP 重测。交付可复现命令、修复前后的状态与耗时、改动文件和剩余未验证事项。如果仍无法取得现场证据，说明具体阻塞与已经排除的原因。把工作留在本地检视，不提交、不推送、不改线上插件。

## 当前已核实的基线

2026-11-27 在该项目根目录使用现有 `.venv` 验证，小红书聚焦测试 9 项、全量 100 项均通过。本地 MCP stdio 握手成功并列出 10 个工具。现有私有连接的 `status` 返回 0.2.1 和 `browser_connected=true`。本机 OpenCLI 为 2.0.2，Claude Code 为 2.1.114。这次交接没有发起小红书联网搜索，新的超时阶段仍待确认。

## 就地复现

先查看版本和工作状态，再运行聚焦回归。

```powershell
git status --short --branch
opencli --version
& .\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -p 'test_xiaohongshu.py' -v
```

下面从同一 MCP 进程读取 `status` 和搜索结果。第一次将 `run_search` 保持为 `False`，只验证本地进程和 Bridge。确认当前 Edge 已授权且没有正在跑的站内查询后，再改为 `True`，发起一次真实搜索。只输出状态、条数、阶段和耗时。

```powershell
@'
import asyncio
import json
import sys
from pathlib import Path
from time import monotonic

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

run_search = False

async def main():
    script = Path("scripts/china_search_mcp.py").resolve()
    server = StdioServerParameters(command=sys.executable, args=["-X", "utf8", str(script)])
    async with stdio_client(server) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await asyncio.wait_for(session.initialize(), timeout=10)
            tools = await asyncio.wait_for(session.list_tools(), timeout=10)
            assert {"status", "search"} <= {tool.name for tool in tools.tools}

            result = await asyncio.wait_for(session.call_tool("status", {}), timeout=15)
            status = result.structuredContent or {}
            print(json.dumps({key: status.get(key) for key in
                              ("status", "runtime_revision", "opencli_installed", "browser_connected")}))
            if not run_search or status.get("browser_connected") is not True:
                return

            started = monotonic()
            result = await asyncio.wait_for(session.call_tool("search", {
                "platform": "xiaohongshu", "query": "合肥 书店", "limit": 1, "latest": False,
            }), timeout=50)
            data = result.structuredContent or {}
            error = (data.get("errors") or [{}])[0]
            diagnostics = data.get("diagnostics") or error.get("diagnostics") or {}
            stage_fields = ("attempt", "phase", "status", "result_status", "elapsed_ms",
                            "timeout_s", "exit_code", "process_reaped")
            print(json.dumps({
                "mcp_error": result.isError,
                "status": data.get("status"),
                "items": len(data.get("items", [])),
                "elapsed_ms": round((monotonic() - started) * 1000),
                "reason_codes": data.get("reason_codes"),
                "diagnostic_id": error.get("diagnostic_id") or diagnostics.get("request_id"),
                "timeout_stage": error.get("timeout_stage"),
                "failure_stage": error.get("failure_stage"),
                "attempts": diagnostics.get("attempts"),
                "cleanup_succeeded": diagnostics.get("cleanup_succeeded"),
                "stages": [{key: stage[key] for key in stage_fields if key in stage}
                           for stage in diagnostics.get("stages", [])],
            }, ensure_ascii=False))

asyncio.run(main())
'@ | & .\.venv\Scripts\python.exe -X utf8 -
```

在本地 MCP 能搜、其他入口失败时，用相同的参数做对照，记录入口、版本、状态和发起端耗时。客户端等待到期与服务返回 `opencli_timeout` 分别记。只有成功取得真实卡片才算实网搜索通过，排序未核实或详情正文只读到部分仍应原样报告。
