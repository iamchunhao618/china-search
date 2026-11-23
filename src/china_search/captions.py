from __future__ import annotations

import json
import math
import re
from html import unescape

from .core import SearchError, batch, new_item, put


def seconds(value: str) -> float:
    if not re.fullmatch(r"(?:\d{2,}:)?\d{2}:\d{2}(?:[.,]\d{1,3})?", value):
        raise ValueError("invalid timestamp")
    bits = value.replace(",", ".").split(":")
    if len(bits) not in (2, 3):
        raise ValueError("invalid timestamp")
    total = float(bits[-1]) + int(bits[-2]) * 60
    if float(bits[-1]) >= 60 or (len(bits) == 3 and int(bits[-2]) >= 60):
        raise ValueError("invalid timestamp")
    if len(bits) == 3:
        total += int(bits[0]) * 3600
    return total


def parse_captions(text: str) -> list[dict]:
    cues = []
    if text.lstrip().startswith(("{", "[")):
        try:
            data = json.loads(text)
            rows = data.get("body") if isinstance(data, dict) else data
            if not isinstance(rows, list):
                raise ValueError()
            for row in rows:
                start, end = float(row["from"]), float(row["to"])
                if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end < start or not isinstance(row["content"], str):
                    raise ValueError()
                if row["content"].strip():
                    cues.append({"start": start, "end": end, "text": row["content"].strip()})
        except (ValueError, TypeError, KeyError):
            raise SearchError("invalid_input", "字幕 JSON 需包含 body:[{from,to,content}] 或同结构数组。") from None
    else:
        for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n")):
            lines = block.strip().splitlines()
            for index, line in enumerate(lines):
                if "-->" not in line:
                    continue
                try:
                    first, second = line.split("-->", 1)
                    start, end = seconds(first.strip()), seconds(second.strip().split()[0])
                    if start < 0 or end < start:
                        raise ValueError()
                except (ValueError, IndexError):
                    raise SearchError("invalid_input", "字幕时间标记无效。") from None
                cue = unescape(re.sub(r"<[^>]*>", "", " ".join(lines[index + 1:]))).strip()
                if cue:
                    cues.append({"start": start, "end": end, "text": cue})
                break
    if not cues:
        raise SearchError("invalid_input", "未找到有效的 SRT、VTT 或 B站 JSON 字幕片段。")
    return cues


def transcript_result(url: str, text: str, language=None) -> dict:
    item = new_item(url, "user_provided_transcript")
    if item["platform"] != "bilibili":
        raise SearchError("invalid_input", "当前字幕导入用于 Bilibili 视频链接。")
    cues = parse_captions(text)
    put(item, "transcript", {"language": language, "kind": "user_provided", "segments": cues}, "supplied_caption_file")
    item["transcript_status"] = "provided"
    item["limitations"].append("字幕由调用者提供；未回源核实其与此 BV/分P 的对应关系。")
    return batch([item])
