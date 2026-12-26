"""Check the local OpenCLI bridge quickly and wake Edge when it is not running.

A closed browser used to surface as a 12 s "navigation timeout". The daemon answers
/status on loopback in milliseconds, so readiness is settled before any page work.

Several Edge profiles can have the extension. OpenCLI then refuses every command that does
not name one, and an idle profile that wakes up for a few seconds is enough to cause that.
The profile that worked last is therefore remembered and named in each command.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
from threading import Lock
from time import monotonic, sleep, time
import urllib.error
import urllib.request

from . import opencli
from .config import data_dir, enabled, get_setting
from .core import SearchError

STATUS_URL = "http://127.0.0.1:19825/status"
# Loopback only. A system proxy must never see or break this request.
_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_wake_lock = Lock()
WINDOWS = os.name == "nt"
WAKE_WAIT_S = 12
RECONNECT_WAIT_S = 6
USUAL_PROFILE_WAIT_S = 3
SWITCH_AFTER_S = 24 * 3600


def daemon_status(timeout=1.5):
    """Return the daemon's status object, or None when it is not listening."""
    request = urllib.request.Request(STATUS_URL, headers={"X-OpenCLI": "1"})
    try:
        with _direct.open(request, timeout=timeout) as reply:
            value = json.loads(reply.read(200_000))
    except (OSError, ValueError, urllib.error.URLError):
        return None
    return value if isinstance(value, dict) else None


def memory_path():
    return data_dir() / "browser-profile.json"


def read_json(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def chosen_profile():
    """The profile the user named in settings. It is used strictly."""
    return get_setting("CHINA_SEARCH_BROWSER_PROFILE") or os.environ.get("OPENCLI_PROFILE", "").strip()


def usual_profile():
    """OpenCLI's own default, or else the profile that worked last."""
    folder = os.environ.get("OPENCLI_CONFIG_DIR")
    config = read_json((Path(folder) if folder else Path.home() / ".opencli") / "browser-profiles.json")
    default, aliases = config.get("defaultContextId"), config.get("aliases")
    if isinstance(default, str) and default.strip():
        return aliases.get(default, default) if isinstance(aliases, dict) else default
    value = read_json(memory_path()).get("profile")
    return value if isinstance(value, str) else ""


def remember(profile):
    """Keep the profile that was used. A substitute replaces it only after a day of absence."""
    path, now = memory_path(), time()
    known = read_json(path)
    age = now - known.get("used_at", 0) if isinstance(known.get("used_at"), (int, float)) else SWITCH_AFTER_S
    if known.get("profile") == profile and age < 3600 or known.get("profile") not in (None, profile) and age < SWITCH_AFTER_S:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        staged = path.with_suffix(".tmp")
        staged.write_text(json.dumps({"profile": profile, "used_at": round(now)}), encoding="utf-8")
        staged.replace(path)
    except OSError:
        pass  # Only a convenience. The search itself can go on.


def route(status):
    """Return (state, profile): ready, substitute, offline, profile_offline or profile_required."""
    if not status:
        return "offline", None
    profiles = [row["contextId"] for row in status.get("profiles") or [] if isinstance(row, dict) and isinstance(row.get("contextId"), str)]
    if chosen := chosen_profile():
        return ("ready" if chosen in profiles else "profile_offline" if profiles else "offline"), chosen
    if not profiles:
        return ("ready" if status.get("extensionConnected") is True else "offline"), None
    usual = usual_profile()
    if usual in profiles:
        return "ready", usual
    if len(profiles) == 1:
        return ("substitute" if usual else "ready"), profiles[0]
    return "profile_required", None


def connected(status):
    return route(status)[0] in ("ready", "substitute")


def edge_path():
    configured = get_setting("CHINA_SEARCH_BROWSER")
    candidates = [configured] if configured else [
        os.path.join(os.environ.get(root, ""), "Microsoft", "Edge", "Application", "msedge.exe")
        for root in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA") if os.environ.get(root)]
    return next((Path(path) for path in candidates if path and Path(path).is_file()), None)


def browser_running(executable):
    try:
        listing = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {executable.name}", "/FO", "CSV", "/NH"],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    return executable.name.lower().encode() in listing.lower()


def launch(executable):
    # --no-startup-window exits within a second because no window keeps Edge alive.
    # A minimized blank window stays up and connects in about one second.
    startup = subprocess.STARTUPINFO()
    startup.dwFlags = subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 7  # SW_SHOWMINNOACTIVE
    # The browser outlives this process, so it must not inherit our output pipes.
    subprocess.Popen([str(executable), "about:blank"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, startupinfo=startup, close_fds=True)


def open_visible(url):
    """Open one page in the user's Edge window, so they can sign in or finish a check themselves."""
    executable = edge_path() if WINDOWS else None
    if executable is None:
        raise SearchError("browser_not_found", "没有找到 Edge，请手动打开该站点。", next_action="open_site_manually")
    subprocess.Popen([str(executable), url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     close_fds=True)


def wait_for(seconds, *states):
    """Poll until the bridge reaches one of `states`. Return the last (status, state, profile)."""
    deadline = monotonic() + seconds
    while True:
        status = daemon_status()
        state, profile = route(status)
        if state in states or monotonic() >= deadline:
            return status, state, profile
        sleep(0.25)


def restart_daemon():
    prefix = opencli.command_prefix()
    if prefix:
        opencli.spawn_quietly([*prefix, "daemon", "restart"], timeout=15)


def disconnected(reason, message, action):
    return SearchError("opencli_unavailable", message, reason_code=reason, failure_stage="browser_bridge",
                       next_action=action)


def ensure_ready(diagnostic=None):
    """Return once a page command can run. Raise a specific, actionable error otherwise."""
    started = monotonic()
    record = diagnostic if diagnostic is not None else {}
    try:
        status = daemon_status()
        state, profile = route(status)
        if state != "ready":
            with _wake_lock:
                status, state, profile = settle(record)
        if state not in ("ready", "substitute"):
            raise not_ready(record, status, state)
        record["state"] = "ready"
        if state == "substitute":
            record["substitute_profile"] = True
        # Named in every later command, so another profile waking up cannot interrupt a read.
        opencli.browser_profile = profile
        if profile and not chosen_profile():
            remember(profile)
        return status
    finally:
        record["elapsed_ms"] = round((monotonic() - started) * 1000)


def settle(record):
    """Bring up whatever is missing: the daemon, Edge, or the usual profile."""
    status, state, profile = wait_for(0)
    if status is None:
        restart_daemon()
        record["daemon_restarted"] = True
        status, state, profile = wait_for(RECONNECT_WAIT_S, "ready", "substitute", "profile_required")
    if state == "offline":
        executable = edge_path() if WINDOWS else None
        if executable and browser_running(executable) is False:
            if not enabled("CHINA_SEARCH_AUTO_START_BROWSER"):
                record["state"] = "browser_closed"
                raise disconnected("browser_not_running", "Edge 没有运行，已按设置不自动启动。", "open_edge")
            launch(executable)
            record["browser_started"] = True
            status, state, profile = wait_for(WAKE_WAIT_S, "ready", "substitute", "profile_required")
        else:
            # The extension's worker reconnects on its own after an idle eviction.
            status, state, profile = wait_for(RECONNECT_WAIT_S, "ready", "substitute", "profile_required")
    if state == "substitute":
        # Give the usual profile, which holds the site logins, a moment to come back.
        status, state, profile = wait_for(USUAL_PROFILE_WAIT_S, "ready")
    elif state in ("profile_required", "profile_offline"):
        status, state, profile = wait_for(RECONNECT_WAIT_S, "ready", "substitute")
    return status, state, profile


def not_ready(record, status, state):
    if status is None:
        record["state"] = "daemon_down"
        return disconnected("daemon_not_running", "OpenCLI 后台服务没有响应。请运行 opencli daemon restart 后重试。",
                            "restart_opencli_daemon")
    record["state"] = state if state.startswith("profile") else "extension_offline"
    if state == "profile_required":
        return disconnected("browser_profile_required", "有多个 Edge 用户配置同时连着 OpenCLI，还不知道该用哪一个。",
                            "close_other_browser_profiles")
    if state == "profile_offline":
        return disconnected("browser_profile_offline", "设置里指定的 Edge 用户配置没有连接。", "open_configured_profile")
    return disconnected("extension_not_connected",
                        "Edge 已运行，但 OpenCLI 扩展没有连上。请在 edge://extensions 确认扩展已启用，或重新加载它。",
                        "enable_browser_extension")
