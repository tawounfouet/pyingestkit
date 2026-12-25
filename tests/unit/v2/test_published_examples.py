"""The first pages a user reads must match the code they install."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pyingestkit

_ROOT = Path(__file__).parents[3]
_README = (_ROOT / "README.md").read_text(encoding="utf-8")


def test_readme_and_quickstart_examples_run_as_published() -> None:
    completed = subprocess.run(
        [sys.executable, str(_ROOT / "scripts/check_published_examples.py")],
        env={**os.environ, "PYTHONPATH": str(_ROOT / "src")},
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert completed.returncode == 0, completed.stderr


def test_readme_installs_the_cli_extra_before_using_pik() -> None:
    install = re.search(r"pip install .*\bcli\b", _README)

    assert install is not None
    assert install.start() < _README.index("pik doctor\n")


def test_readme_links_the_release_notes_of_the_current_version() -> None:
    assert f"docs/releases/v{pyingestkit.__version__}.md" in _README
