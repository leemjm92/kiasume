"""Score the already-classified postings with LiquidAI d1-2B, locally, for comparison with Haiku.

Run with the lfm3 project's environment (it has mlx-vlm with d1 support and the shared model manager):

    cd ~/Desktop/projects/lfm3 && .venv/bin/python \
        ~/Desktop/projects/jobs-filter/experiments/d1_compare.py \
        --db ~/Desktop/projects/jobs-filter/data/jobs.db \
        --resume ~/Desktop/projects/jobs-filter/.orca/drops/resume-latest.pdf \
        --out ~/Desktop/projects/jobs-filter/data/experiments/d1_vs_haiku.json

Two d1 calls per posting:
  A. "Can I do it" - the lfm3 resume screener (use case 4) reversed: the state is MY resume and
     the questions are THIS posting's requirements (evidence score + evidence quote each), plus a
     seniority check. Requirements are pulled from the posting by a local parser (no LLM).
     Composite and must-have gate are computed exactly as in lfm3's uc4 assess().
  B. "Do I want it" - the state is the posting; fixed questions taken from profile.md.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
from pathlib import Path

LFM3 = Path.home() / "Desktop/projects/lfm3"
sys.path.insert(0, str(LFM3))

import fitz  # noqa: E402  (pymupdf, from the lfm3 env)

from app.core import MANAGER  # noqa: E402
from app.usecases.uc4_resume import LEVELS, POLICY, assess  # noqa: E402

MODEL = "d1-2B"
MAX_REQS = 7  # 2 questions each + seniority = 15, inside d1's trained set size of 16

# ---------------------------------------------------------------- requirement parser

REQ_HEAD = re.compile(
    r"require|qualif|looking for|look for|you have|you bring|you'll bring|you will bring|must|who you are|about you|"
    r"skills|to meet the challenges|what you need|you should have|ideal candidate|experience", re.I)
NICE_HEAD = re.compile(r"nice|prefer|bonus|plus|good.to.have|desir|advantage", re.I)
OTHER_HEAD = re.compile(
    r"^about\b|interview|what you (?:will|'ll|’ll) do|responsibilit|working on|benefit|perks|why |we offer|"
    r"learn more|the team|role\b|day.to.day|what we do|compensation|salary|how to apply|equal opportunit", re.I)
BULLET = re.compile(r"^\s*(?:[-·•*▪●◦]|\d+[.)])\s+")
# Company blurbs and application instructions that sit inside requirement sections.
BOILERPLATE = re.compile(
    r"\bapply\b|application|confiden|shortlisted|www\.|https?://|@|\bwe offer|offers? a (?:rewarding|wide)|"
    r"equal opportunit|is the lead|our (?:technical )?focus|we conduct|visit our|regret", re.I)
# A company-description line ends the requirement section even without a heading.
COMPANY_BLURB = re.compile(
    r"\bis the (?:world|data|leading|lead)|headquartered|founded in|organi[sz]ations worldwide|our (?:shared )?mission|"
    r"mission of|statutory board|^about\b|interview process", re.I)


def _is_heading(line: str) -> bool:
    s = line.strip()
    return bool(s) and not BULLET.match(s) and len(s) < 80 and (s.endswith(":") or len(s.split()) <= 6)


def extract_requirements(description: str) -> list[dict]:
    reqs: list[dict] = []
    section = None  # "must" | "nice" | None
    for raw in (description or "").split("\n"):
        line = raw.strip()
        if not line:
            continue
        if _is_heading(line):
            if NICE_HEAD.search(line):
                section = "nice"
            elif REQ_HEAD.search(line):
                section = "must"
            elif OTHER_HEAD.search(line):
                section = None
            continue
        if COMPANY_BLURB.search(line):
            section = None
            continue
        if section is None:
            continue
        text = BULLET.sub("", line)
        # Bullets crammed into one line ("- A - B - C") or paragraph-style sections
        # (common on Careers@Gov): split into items / sentences.
        if BULLET.match(line):
            parts = re.split(r"\s+[-·•]\s+(?=[A-Z])", text)
        else:
            parts = re.split(r"(?<=[.;])\s+", text)
        for p in parts:
            p = p.strip(" .;")[:300]
            if len(p) >= 15 and not BOILERPLATE.search(p):
                reqs.append({"text": p, "must": section == "must"})
    if not reqs:  # fallback: requirement-like sentences anywhere
        for s in re.split(r"(?<=[.;])\s+|\n", description or ""):
            s = BULLET.sub("", s.strip()).strip(" .;")
            if 15 <= len(s) <= 300 and re.search(r"experience|proficien|knowledge|degree|familiar|years", s, re.I):
                reqs.append({"text": s, "must": True})
    musts = [r for r in reqs if r["must"]][:MAX_REQS]
    nices = [r for r in reqs if not r["must"]][: MAX_REQS - len(musts)]
    out = musts + nices
    for i, r in enumerate(out):
        r["id"] = f"r{i}"
    return out


def required_years(description: str) -> int | None:
    m = re.findall(r"(\d{1,2})\s*\+?\s*(?:-\s*\d{1,2}\s*)?(?:years|yrs)", description or "", re.I)
    vals = [int(v) for v in m if 0 < int(v) <= 20]
    return min(vals) if vals else None


# ---------------------------------------------------------------- d1 questions

def fit_questions(reqs: list[dict], years: int | None) -> dict:
    q = {}
    for r in reqs:
        q[f"req:{r['id']}"] = {"type": "score", "criteria": LEVELS,
                               "instructions": f"How much evidence does the resume give that the candidate: {r['text']}? "
                                               "Count only work, study or projects described, not a bare skills list."}
        q[f"ev:{r['id']}"] = {"type": "text",
                              "instructions": f"Quote the resume line that best shows the candidate: {r['text']}."}
    level = f"a role asking for about {years}+ years of experience" if years else "a mid-to-senior role"
    q["seniority"] = {"type": "noul", "instructions": f"Does the candidate's seniority fit {level}?"}
    return q


PREF_QUESTIONS = {
    "role_type": {"type": "choice", "instructions": "What kind of role is this mainly?",
                  "criteria": {"ai_engineering": "AI or ML engineering",
                               "internal_tooling_platform": "Internal tooling or platform engineering",
                               "forward_deployed_solutions": "Forward-deployed, solutions or customer-facing engineering",
                               "software_engineering": "General software engineering",
                               "data": "Data engineering or data science",
                               "research": "Research",
                               "product_or_management": "Product or people management",
                               "non_technical": "Non-technical work"}},
    "llm_agents": {"type": "noul", "instructions": "Does the role involve building LLM applications or AI agents?"},
    "internal": {"type": "noul", "instructions": "Are internal teams the main users of what this role builds?"},
    "client_problems": {"type": "noul",
                        "instructions": "Does the role involve working with clients or customers to solve their problems?"},
    "local_privacy": {"type": "noul", "instructions": "Does the role involve on-premise or self-hosted models, "
                                                       "privacy, or sensitive data?"},
    "deep_swe": {"type": "noul", "instructions": "Is deep large-scale distributed systems or low-level systems "
                                                  "engineering the core of the role?"},
    "people_mgmt": {"type": "noul", "instructions": "Is the role mainly about managing people?"},
}


def preference_score(a: dict) -> float:
    """Hand-set weights mirroring profile.md priorities; a first guess, not tuned."""
    p = {k: a[k]["noul"] for k in ("llm_agents", "internal", "client_problems", "local_privacy", "deep_swe",
                                   "people_mgmt")}
    s = 0.4 * p["llm_agents"] + 0.3 * max(p["internal"], p["client_problems"]) + 0.1 * p["local_privacy"] \
        + 0.2 * (1 - p["deep_swe"])
    return s * (1 - 0.7 * p["people_mgmt"])


# ---------------------------------------------------------------- run

def spearman(xs: list[float], ys: list[float]) -> float:
    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2
            i = j + 1
        return r
    rx, ry = ranks(xs), ranks(ys)
    n = len(xs)
    mx, my = sum(rx) / n, sum(ry) / n
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    vx = sum((a - mx) ** 2 for a in rx) ** 0.5
    vy = sum((b - my) ** 2 for b in ry) ** 0.5
    return cov / (vx * vy) if vx and vy else float("nan")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, required=True)
    ap.add_argument("--resume", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    with fitz.open(args.resume) as doc:
        resume = "\n".join(p.get_text("text", sort=True) for p in doc).strip()

    db = sqlite3.connect(args.db)
    db.row_factory = sqlite3.Row
    rows = db.execute(
        "SELECT j.id, j.title, j.company, j.description, c.fit, c.score, c.payload "
        "FROM jobs j JOIN classifications c ON c.job_id = j.id ORDER BY c.score DESC").fetchall()

    results = []
    t_all = time.perf_counter()
    for i, r in enumerate(rows, 1):
        reqs = extract_requirements(r["description"])
        years = required_years(r["description"])
        job = {"requirements": [{"id": q["id"], "must": q["must"], "text": q["text"]} for q in reqs]}
        t0 = time.perf_counter()
        fit = MANAGER.decide(MODEL, resume, fit_questions(reqs, years)) if reqs else None
        pref = MANAGER.decide(MODEL, r["description"] or r["title"], PREF_QUESTIONS)
        ms = (time.perf_counter() - t0) * 1000
        # uc4's keyword-stuffing flag is for screening strangers; neutral for my own resume.
        assessment = assess(job, {**fit["answers"], "stuffing": {"noul": 0.0}}, POLICY) if fit else \
            {"composite": None, "gate_ok": None, "decision": "no_requirements_found", "reasons": []}
        pscore = preference_score(pref["answers"])
        comp = assessment["composite"]
        combined = None if comp is None else round(100 * (0.5 * comp + 0.5 * pscore), 1)
        haiku = json.loads(r["payload"])
        results.append({
            "id": r["id"], "title": r["title"], "company": r["company"],
            "haiku": {"fit": r["fit"], "score": r["score"], "role_type": haiku["role_type"],
                      "summary": haiku["summary"], "gaps": haiku["gaps"][:3]},
            "d1": {
                "requirements": [{**q, "evidence_level": fit["answers"][f"req:{q['id']}"].get("score") if fit else None,
                                  "value": round(float(fit["answers"][f"req:{q['id']}"]["probabilities"].get("1", 0)) * 0.5
                                                 + float(fit["answers"][f"req:{q['id']}"]["probabilities"].get("2", 0)), 3)
                                  if fit else None,
                                  "evidence": fit["answers"][f"ev:{q['id']}"].get("text") if fit else None}
                                 for q in reqs],
                "required_years": years,
                "seniority_fit": round(fit["answers"]["seniority"]["noul"], 3) if fit else None,
                "composite": comp, "decision": assessment["decision"], "reasons": assessment["reasons"],
                "role_type": pref["answers"]["role_type"].get("choice"),
                "pref": {k: round(v["noul"], 3) for k, v in pref["answers"].items() if "noul" in v},
                "preference_score": round(pscore, 3),
                "combined": combined,
                "ms": round(ms, 1),
            },
        })
        print(f"[{i}/{len(rows)}] haiku {r['fit']:6} {r['score']:3} | d1 {assessment['decision']:16} "
              f"comp={comp if comp is None else round(comp, 2)} pref={pscore:.2f} combined={combined} "
              f"reqs={len(reqs)} {ms:.0f}ms | {r['title'][:50]}", flush=True)

    scored = [x for x in results if x["d1"]["combined"] is not None]
    hs = [x["haiku"]["score"] for x in scored]
    summary = {
        "n": len(results), "n_with_requirements": len(scored),
        "total_s": round(time.perf_counter() - t_all, 1),
        "mean_ms_per_posting": round(sum(x["d1"]["ms"] for x in results) / len(results), 1),
        "spearman_haiku_vs_d1_combined": round(spearman(hs, [x["d1"]["combined"] for x in scored]), 3),
        "spearman_haiku_vs_d1_resume_composite": round(spearman(hs, [x["d1"]["composite"] for x in scored]), 3),
        "spearman_haiku_vs_d1_preference": round(spearman(hs, [x["d1"]["preference_score"] for x in scored]), 3),
    }
    top_h = {x["id"] for x in sorted(scored, key=lambda x: -x["haiku"]["score"])[:10]}
    top_d = {x["id"] for x in sorted(scored, key=lambda x: -x["d1"]["combined"])[:10]}
    summary["top10_overlap"] = len(top_h & top_d)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"summary": summary, "results": results}, indent=1, ensure_ascii=False))
    print(json.dumps(summary, indent=1))
    MANAGER.shutdown()


if __name__ == "__main__":
    main()
