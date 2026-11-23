"""Run from a source checkout without pip installing the project."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from china_search.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
