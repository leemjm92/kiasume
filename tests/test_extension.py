"""The browser extension's page scripts against made-up LinkedIn pages, in headless Chrome.

extension/test/run.mjs does the work (see its header); this runs it with the rest of the suite and
skips when node or Google Chrome isn't installed.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

RUN = Path(__file__).resolve().parent.parent / "extension" / "test" / "run.mjs"


def test_extension_captures_fixture_pages():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    proc = subprocess.run([node, str(RUN)], capture_output=True, text=True, encoding="utf-8", timeout=300)
    if proc.returncode == 2:
        pytest.skip(proc.stdout.strip() or "Google Chrome not found")
    assert proc.returncode == 0, proc.stdout + proc.stderr
