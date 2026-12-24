"""The files the spec uploads: a resume PDF, a browser-extension export, and two that aren't what they say."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pymupdf

FOLDER = Path("/tmp/kiasume-bombadil-fixtures")  # also in kiasume.bombadil.ts


def main() -> None:
    FOLDER.mkdir(exist_ok=True)
    doc = pymupdf.open()
    doc.new_page().insert_text((50, 72), ["Sam Lim, data analyst in Singapore, four years."] * 8)
    # Each file is swapped in whole: another copy of run.sh may be reading it.
    doc.save(FOLDER / "resume.pdf.new")
    with zipfile.ZipFile(FOLDER / "capture.zip.new", "w") as z:
        z.writestr("manifest.json", json.dumps({"format": "kiasume-capture", "version": 1, "exported_at": "2026-12-01T09:30:00Z", "count": 3}))
        for i in range(3):
            pid = str(4000000001 + i)
            z.writestr(f"postings/{pid}.json", json.dumps({
                "id": pid, "url": f"https://www.linkedin.com/jobs/view/{pid}", "title": f"Zoo Data Analyst {i}", "company": "Example Zoo",
                "details": "Singapore · 3 days ago", "description": "Count the zebras. " * 20, "captured_at": "2026-12-01T09:00:00Z"}))
    for name in ("resume.pdf", "capture.zip"):
        (FOLDER / f"{name}.new").replace(FOLDER / name)
    for name in ("not-a.pdf", "not-a.zip"):
        (FOLDER / name).write_text("hello", encoding="utf-8")


if __name__ == "__main__":
    main()
