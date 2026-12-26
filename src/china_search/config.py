"""Read local key configuration as literal data; never mutate process settings."""
from __future__ import annotations

import os
from pathlib import Path
import re

from .core import SearchError

KEYS = ("AMAP_API_KEY", "TAVILY_API_KEY")
MAX_ENV_BYTES = 65536


def configuration_paths():
    paths = [Path.cwd().resolve() / ".env"]
    # Source checkouts and portable skill bundles share this layout. A pip installation
    # should not accidentally read a .env from Python's installation directories.
    bundle = Path(__file__).resolve().parents[2]
    if (bundle / "SKILL.md").is_file() and (bundle / "scripts/china_search.py").is_file():
        candidate = bundle / ".env"
        if candidate not in paths:
            paths.append(candidate)
    return paths


def read_dotenv(path, names):
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_ENV_BYTES + 1)
    except FileNotFoundError:
        return {}
    except OSError:
        raise SearchError("configuration_required", "无法读取本地 .env 文件，请检查文件权限。") from None
    if len(raw) > MAX_ENV_BYTES:
        raise SearchError("configuration_required", ".env 文件超过 64 KB，请只保留需要的本地配置。")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeError:
        raise SearchError("configuration_required", ".env 文件请保存为 UTF-8 编码。") from None
    result = {}
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(r"(?:export[ \t]+)?([A-Za-z_][A-Za-z_0-9]*)[ \t]*=(.*)", line)
        if match is None:
            if any(re.match(r"(?:export[ \t]+)?" + name + r"\b", line) for name in names):
                raise SearchError("configuration_required", f".env 第 {number} 行格式无效，请使用 变量名=值。")
            continue  # Other applications may share the current project's .env.
        name, value = match.groups()
        if name not in names:
            continue
        value = value.strip()
        if value.startswith(("'", '"')):
            quoted = re.fullmatch(r"(['\"])(.*?)\1[ \t]*(?:#.*)?", value)
            if quoted is None:
                raise SearchError("configuration_required", f".env 第 {number} 行引号未正确闭合。")
            value = quoted.group(2)
        else:
            value = "" if value.startswith("#") else re.split(r"[ \t]+#", value, maxsplit=1)[0].strip()
        result[name] = value.strip()
    return result


def load_settings(names=KEYS):
    values, sources = {}, {name: None for name in names}
    paths = configuration_paths()
    for path in paths:
        unresolved = tuple(name for name in names if name not in values)
        if not unresolved:
            break
        for name, value in read_dotenv(path, unresolved).items():
            if value:
                values[name], sources[name] = value, str(path)
    for name in names:
        if name not in values and (value := os.environ.get(name, "").strip()):
            values[name], sources[name] = value, "environment"
    return {"values": values, "sources": sources, "files": [str(path) for path in paths]}


def get_setting(name):
    return load_settings((name,))["values"].get(name, "")


def data_dir():
    configured = get_setting("CHINA_SEARCH_DATA_DIR")
    return Path(configured).expanduser() if configured else Path(__file__).resolve().parents[2] / "local-output"


def enabled(name, default=True):
    value = get_setting(name).strip().lower()
    return default if not value else value not in ("0", "false", "no", "off")
