"""Run the README and quickstart examples exactly as published.

The interpreter that runs this script must have PyIngestKit installed: CI uses a clean
environment that only holds the built wheel.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGES = ("README.md", "docs/getting-started/quickstart.md")


def _single_block(page: str, text: str, language: str) -> str:
    blocks: list[str] = re.findall(rf"^```{language}\n(.*?)^```", text, re.DOTALL | re.MULTILINE)
    if len(blocks) != 1:
        raise SystemExit(f"{page}: expected one {language} block, found {len(blocks)}")
    return blocks[0]


def check(page: str) -> None:
    text = (ROOT / page).read_text(encoding="utf-8")
    source = _single_block(page, text, "csv")
    program = _single_block(page, text, "python")
    with tempfile.TemporaryDirectory() as directory:
        workspace = Path(directory)
        (workspace / "customers.csv").write_text(source, encoding="utf-8")
        (workspace / "ingest.py").write_text(program, encoding="utf-8")
        completed = subprocess.run(
            [sys.executable, "ingest.py"],
            cwd=workspace,
            capture_output=True,
            text=True,
            timeout=60,
        )
    if completed.returncode != 0 or "succeeded" not in completed.stdout:
        raise SystemExit(f"{page}: example failed\n{completed.stdout}{completed.stderr}")
    print(f"OK: {page} -> {completed.stdout.strip()}")


if __name__ == "__main__":
    for published_page in PAGES:
        check(published_page)
