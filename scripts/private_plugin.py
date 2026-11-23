"""Build the personal plugin ZIP or run its local Secure MCP Tunnel bridge."""
from __future__ import annotations

import argparse
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
from time import monotonic, sleep
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "plugin/china-search-private"
SKILL = "skills/china-search/"
TUNNEL_ID = re.compile(r"tunnel_(?:[a-z0-9]{4}_)?[a-z0-9]{32}")
APP_ID = re.compile(r"(?:asdk_app_|connector_|templated_apps_)[a-zA-Z0-9][a-zA-Z0-9_-]*")


def build_plugin(app_id=None, output_dir=None):
    manifest = json.loads((PACKAGE / "plugin.json").read_text(encoding="utf-8"))
    app_binding = None
    if app_id:
        app_id = app_id.removeprefix("plugin_")
        if not APP_ID.fullmatch(app_id):
            raise ValueError("请使用已连接的 ChatGPT MCP App ID。")
        manifest["extensions"]["com.openai"]["apps"] = "./.app.json"
        app_binding = {"apps": {"china-search": {"id": app_id}}}
    files = {
        SKILL + "SKILL.md": PACKAGE / (SKILL + "SKILL.md"),
        SKILL + "references/tools.md": PACKAGE / (SKILL + "references/tools.md"),
    }
    for reference in ("dining.md", "travel.md", "outings.md", "learning.md", "evidence.md", "shopping.md"):
        files[SKILL + "references/" + reference] = ROOT / "references" / reference
    output_dir = Path(output_dir) if output_dir is not None else ROOT / "dist"
    output_dir.mkdir(parents=True, exist_ok=True)
    kind = "connected" if app_binding else "workflow"
    archive = output_dir / f"{manifest['name']}-{manifest['version']}-{kind}.zip"
    staged = archive.with_suffix(".zip.tmp")
    try:
        with ZipFile(staged, "w", compression=ZIP_DEFLATED) as package:
            package.writestr("plugin.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
            if app_binding:
                package.writestr(".app.json", json.dumps(app_binding, indent=2) + "\n")
                overlay = json.loads((PACKAGE / ".codex-plugin/plugin.json").read_text(encoding="utf-8"))
                overlay["version"] = manifest["version"]
                package.writestr(".codex-plugin/plugin.json", json.dumps(overlay, ensure_ascii=False, indent=2) + "\n")
            for name, source in files.items():
                package.write(source, name)
        staged.replace(archive)
    finally:
        staged.unlink(missing_ok=True)
    return archive


def local_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def wait_for_server(process, port):
    request = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "local-check", "version": "1"},
    }})
    deadline = monotonic() + 12
    while process.poll() is None and monotonic() < deadline:
        connection = HTTPConnection("127.0.0.1", port, timeout=1)
        try:
            connection.request("POST", "/mcp", request,
                               {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
            reply = connection.getresponse()
            if reply.status == 200 and json.load(reply).get("result", {}).get("serverInfo", {}).get("name") == "China Search":
                return
        except (OSError, ValueError):
            pass
        finally:
            connection.close()
        sleep(0.2)
    raise RuntimeError("本机 China Search MCP 未启动成功。")


def run_bridge(tunnel_client):
    sys.path.insert(0, str(ROOT / "src"))
    from china_search.config import load_settings
    from china_search.core import SearchError

    os.chdir(ROOT)
    try:
        config = load_settings(("CONTROL_PLANE_TUNNEL_ID", "CONTROL_PLANE_API_KEY"))["values"]
    except SearchError as error:
        raise RuntimeError(error.message) from None
    tunnel_id = config.get("CONTROL_PLANE_TUNNEL_ID", "")
    key = config.get("CONTROL_PLANE_API_KEY")
    if not TUNNEL_ID.fullmatch(tunnel_id) or not key:
        raise RuntimeError("请在项目 .env 填写有效的 CONTROL_PLANE_TUNNEL_ID 和受限的 CONTROL_PLANE_API_KEY。")
    if not tunnel_client.is_file():
        raise RuntimeError("找不到官方 tunnel-client.exe，请在 --tunnel-client 指定路径。")
    port = local_port()
    server_environment = dict(os.environ)
    server_environment.pop("CONTROL_PLANE_API_KEY", None)
    process = subprocess.Popen([sys.executable, "-X", "utf8", str(ROOT / "scripts/china_search_mcp.py"),
                                "--transport", "streamable-http", "--port", str(port)], env=server_environment)
    try:
        wait_for_server(process, port)
        print("China Search 本机服务已就绪，正在连接私有隧道。", flush=True)
        tunnel = subprocess.Popen([str(tunnel_client), "run", "--mcp.server-url", f"http://127.0.0.1:{port}/mcp",
                                   "--control-plane.tunnel-id", tunnel_id, "--control-plane.api-key",
                                   "env:CONTROL_PLANE_API_KEY", "--health.listen-addr", "127.0.0.1:0"],
                                  env=dict(os.environ, CONTROL_PLANE_API_KEY=key))
        try:
            while process.poll() is None and tunnel.poll() is None:
                sleep(0.5)
            if process.poll() is not None:
                raise RuntimeError("本机 MCP 服务已退出，私有隧道随即停止。")
            return tunnel.returncode
        finally:
            stop_process(tunnel)
    finally:
        stop_process(process)


def stop_process(process):
    if process.poll() is None:
        process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="构建私有插件 ZIP")
    build.add_argument("--app-id", help="已在 ChatGPT 注册的 MCP App ID，省略则只打包工作流")
    run = commands.add_parser("run", help="启动本机服务与 OpenAI Secure MCP Tunnel")
    run.add_argument("--tunnel-client", type=Path,
                     default=ROOT / "local-output/tunnel-client/tunnel-client.exe")
    args = parser.parse_args()
    try:
        if args.command == "build":
            print(build_plugin(args.app_id))
            return 0
        return run_bridge(args.tunnel_client.resolve())
    except (RuntimeError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
