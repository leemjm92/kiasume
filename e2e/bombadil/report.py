"""What a campaign found: `uv run python e2e/bombadil/report.py <out folder> <bombadil binary>` (run.sh calls it).

Each distinct violation once, with its evidence, how many states showed it, and the actions just before
the first one; then the server's own errors; then what was reached, because a property nothing
triggered proves nothing. Digits don't make a violation distinct (ids, counts, sizes). Failures the
harness makes up (bin/claude's failures and refusals, serve.py's 404s) are counted, not listed.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

MADE_UP = re.compile(r"fake claude|\(mocked\)|answered HTTP 404|That doesn't look like a job posting")


def key(s: str, prop: str = "", path: str = "") -> str:
    if prop == "noSidewaysScroll":  # the words around it are often typed ones too: one per kind of element and page
        return f"{s.split('>')[0]} on {re.sub(r'^/apply/.*', '/apply', path)}"
    s = re.sub(r'^(<[^>]*>) ".*" near ', r"\1 near ", s)  # an element's own text may be what was typed
    return re.sub(r"\d+", "#", s)


def shorten(v: Any, n: int = 420) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    s = re.sub(r"http://127\.0\.0\.1:\d+", "", s)
    s = re.sub(r"\s*\n\s*", " | ", s)
    return s if len(s) <= n else s[:n] + "…"


def evidence(violation: Any) -> list[str]:
    """The extractor values the violated formula read; one per item of a list."""
    if isinstance(violation, dict):
        if violation.get("snapshots"):
            values = [s["value"] for s in violation["snapshots"]]
            return [shorten(x) for v in values for x in (v if isinstance(v, list) else [v])]
        for v in violation.values():
            if found := evidence(v):
                return found
    if isinstance(violation, list):
        return [e for v in violation for e in evidence(v)]
    return []


def action(a: Any) -> str:
    if not isinstance(a, dict):
        return str(a)
    kind, arg = next(iter(a.items()))
    if "fingerprint" in arg:
        f = arg["fingerprint"]
        what = next((f[k] for k in ("accessible_name", "text_content", "placeholder", "name_attr", "id") if f.get(k)), "")
        return f"{kind} <{f.get('tag')}> {shorten(what, 50)!r}"
    if kind == "Custom":
        return f"{arg['name']}()"
    return f"{kind} {shorten(arg, 60)}"


def states(bombadil: str, trace: Path) -> list[dict[str, Any]]:
    p = subprocess.run([bombadil, "trace", "--json", str(trace)], capture_output=True, text=True, encoding="utf-8")
    if p.returncode:
        print(f"!! {trace.name} can't be read: {p.stderr.strip()[:300]}")
    lines = (json.loads(line) for line in p.stdout.splitlines())
    return [x["metadata"] for x in lines if "metadata" in x]  # the last line only says why the run ended


def server_errors(log: str) -> tuple[Counter[str], int]:
    """Tracebacks (their last line, and where in kiasume), refusals of the lock-down; made-up ones only counted."""
    found: Counter[str] = Counter()
    made_up = 0
    for block in re.split(r"(?m)^(?=Traceback \(most recent call last\):)", log)[1:]:
        m = re.search(r"(?m)^[A-Za-z_][\w.]*(?:: .*)?$", block.split("\n", 1)[1])
        last = m.group(0) if m else "?"
        if MADE_UP.search(last):
            made_up += 1
            continue
        where = re.findall(r'File ".*?/(src/kiasume/\S+)", line (\d+)', block)
        found[shorten(last) + (f"  at {where[-1][0]}:{where[-1][1]}" if where else "")] += 1
    return found, made_up


def main(out: Path, bombadil: str) -> None:
    findings: dict[tuple[str, str], dict[str, Any]] = {}
    reached: dict[str, Counter[str]] = {}
    ran: list[str] = []
    for trace in sorted(out.glob("*.bin")):
        name = trace.stem
        all_states = states(bombadil, trace)
        paths: Counter[str] = Counter()
        recent: list[str] = []
        for m in all_states:
            path = unquote(urlsplit(m["state"]["url"]).path)
            paths[re.sub(r"^/apply/.*", "/apply/…", path)] += 1
            recent = [*recent[-4:], action(m["action"])]
            for v in m["violations"]:
                for e in evidence(v["violation"]) or [""]:
                    # Both exception properties read the same list.
                    if v["name"] == ("noUncaughtExceptions" if e.startswith("Uncaught (in promise)") else "noUnhandledPromiseRejections"):
                        continue
                    f = findings.setdefault((v["name"], key(e, v["name"], path)), {"evidence": e, "states": Counter(), "path": path, "before": list(recent),
                                                                "at": (m["timestamp"] - all_states[0]["timestamp"]) / 1e6})
                    f["states"][name] += 1
            for s in m["snapshots"]:
                if s["name"] == "reached":
                    reached.setdefault(name, Counter()).update({key(x) for x in s["value"]})
        ran.append(f"  {name}: {len(all_states)} states; " + ", ".join(f"{p} {n}" for p, n in paths.most_common(6)))

    print(f"== {len(findings)} distinct violations")
    for (prop, _), f in sorted(findings.items(), key=lambda x: (x[0][0], -sum(x[1]["states"].values()))):
        seen = ", ".join(f"{n} ×{c}" for n, c in f["states"].most_common())
        print(f"\n{prop}: {f['evidence']}\n  states: {seen}\n  first: {f['path']} at {f['at']:.1f} s, after "
              + " → ".join(f["before"]))

    print("\n== server errors")
    made_up = 0
    for log in sorted(out.glob("*.server.log")):
        errors, n = server_errors(log.read_text(encoding="utf-8", errors="replace"))
        made_up += n
        for e, c in errors.most_common():
            print(f"  {log.name.split('.')[0]} ×{c}: {e}")
    print(f"  (and {made_up} made-up failures, as intended)")

    print("\n== reached (states)", *ran, sep="\n")
    for name, c in sorted(reached.items()):
        print(f"  {name}: " + "; ".join(f"{k} {n}" for k, n in c.most_common(30)))
    missing = [log.name.removesuffix(".log") for log in sorted(out.glob("*.log"))
               if not log.name.endswith(".server.log") and not log.with_suffix(".bin").exists()]
    if missing:
        print(f"!! no trace from: {', '.join(missing)} (see their .log)")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
