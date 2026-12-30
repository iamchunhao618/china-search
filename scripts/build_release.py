"""Build a portable, allowlisted Codex skill ZIP from this checkout."""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def build_release(output_dir=None):
    # A mistakenly filled example must never turn into a credential-bearing release.
    example = (ROOT / ".env.example").read_text(encoding="utf-8-sig")
    for line in example.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and not re.fullmatch(r"(?:AMAP_API_KEY|TAVILY_API_KEY|CHINA_SEARCH_VISION_API_KEY)=", line):
            raise ValueError("Release .env.example must contain blank key entries only.")
    version = re.search(r'^__version__ = "([^"]+)"', (ROOT / "src/china_search/__init__.py").read_text(),
                        re.MULTILINE).group(1)
    files = [Path(name) for name in ("SKILL.md", ".env.example", "china-search.ps1", "scripts/china_search.py",
                                   "requirements.txt", "docs/cli-contract.md", "docs/amap.md",
                                   "docs/browser-search.md", "references/dining.md", "references/travel.md",
                                   "references/outings.md", "references/learning.md", "references/evidence.md",
                                   "references/tools.md", "references/shopping.md", "docs/marketplaces.md",
                                   "docs/xiaohongshu-0.2.1.md", "docs/local-video.md", "scripts/setup-local-video.ps1",
                                   "docs/reliability.md", "docs/ranking.md", "pyproject.toml",
                                   "scripts/china_search_mcp.py", "start-china-search.cmd")]
    files.extend(path.relative_to(ROOT) for path in (ROOT / "src/china_search").glob("*.py"))
    files.extend(path.relative_to(ROOT) for path in (ROOT / "src/china_search/webui").iterdir() if path.is_file())
    output_dir = Path(output_dir) if output_dir is not None else ROOT / "dist"
    output_dir.mkdir(parents=True, exist_ok=True)
    archive = output_dir / f"china-search-{version}.zip"
    staged = archive.with_suffix(".zip.tmp")
    try:
        with zipfile.ZipFile(staged, "w", compression=zipfile.ZIP_DEFLATED) as package:
            for relative in sorted(files):
                entry = zipfile.ZipInfo("china-search/" + relative.as_posix(), date_time=(2020, 1, 1, 0, 0, 0))
                entry.compress_type = zipfile.ZIP_DEFLATED
                entry.external_attr = 0o100644 << 16
                package.writestr(entry, (ROOT / relative).read_bytes())
        staged.replace(archive)
    finally:
        staged.unlink(missing_ok=True)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    archive.with_suffix(".zip.sha256").write_text(f"{digest}  {archive.name}\n", encoding="ascii")
    return archive


if __name__ == "__main__":
    print(build_release())
