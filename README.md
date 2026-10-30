# jobs-filter

Collects Singapore job postings from a few sources, politely, and rates each one
against `profile.md` with Claude.

```
sources ──list──> rule filters ──detail──> dedupe ──> SQLite ──> Claude ──> markdown digest
```

| Source | How | Notes |
|---|---|---|
| `mcf` - MyCareersFuture | JSON API used by its website | Best SG coverage; structured salary, skills, level |
| `careers_gov` - Careers@Gov | Home page's embedded job list + JSON-LD on each job page | `robots.txt` disallows `/api/`, so it's never called |
| `ats` - company boards | Greenhouse / Lever / Ashby public APIs | One request per company; edit the list in `config.toml`. Overseas *remote* roles are kept if the description doesn't restrict hiring to other countries |
| `linkedin` - guest endpoints | Logged-out search + detail HTML | Disallowed by LinkedIn's robots.txt and ToS; enabled by explicit opt-in with very conservative limits (below). Never uses your account |

## Politeness

All HTTP goes through `src/jobs_filter/http.py`:
- robots.txt (and Crawl-delay) is honoured, unless a source opts out explicitly
- per-host minimum interval + jitter (`[rate_limit]`, per-host overrides)
- hard per-host request budget per run
- retries on 429/5xx with `Retry-After` and capped exponential backoff
- a 403 / 999 (blocked), or 3 consecutive 429s, stops all traffic to that host for the rest of the run
- LinkedIn only (`jobs-filter linkedin-session`, not part of `fetch`): rounds 5-10 min
  apart, each with 1-3 random queries (next page, newest first) and 3-8 random detail
  fetches, until nothing new is left; then no LinkedIn until a random time 08:00-11:00 the
  next day. 9-18s between requests plus a 30-120s pause on ~1 in 5; no retries; the first
  429 / 403 / 999 / login-wall redirect stops it and starts a 48h cooldown.
  `jobs-filter schedule install` adds a launchd job that checks every 30 min and starts a
  session only when one is due.
- postings already in the DB are never re-fetched; detail fetches are capped per run
  (`max_details_per_run`) and the rest are picked up on the next run

## Setup

```sh
uv sync
cp profile.example.md profile.md   # then describe yourself (gitignored)
uv run jobs-filter health        # one small probe per source
```

## Use

```sh
uv run jobs-filter fetch                 # collect new postings
uv run jobs-filter classify --limit 50   # rate pending postings
uv run jobs-filter report --days 1       # digest of strong/maybe -> data/reports/YYYY-MM-DD.md
uv run jobs-filter run                   # all three

uv run jobs-filter show mcf:<uuid>                         # inspect one posting
uv run jobs-filter mark mcf:<uuid> not_interested --note "pure sales"   # calibrate
uv run jobs-filter refilter              # after editing filters: re-check stored rejects
```

Every rejected posting stays in `data/jobs.db` with its reason (`status = 'filtered'`).
Company-board rejects include the full description; MCF / Careers@Gov / LinkedIn rejects
have list-level fields only, because their detail page is never fetched.

Your `mark` verdicts are fed back into the classifier prompt as examples.

Inside Claude Code, `/scrape` runs the pipeline and summarises the digest.

## Classifier

Configured under `[classifier]` in `config.toml`:
- `backend = "claude-cli"` uses your Claude subscription through headless `claude -p`
  (no tools, no MCP, no settings, empty working directory - the posting can only be read).
- `backend = "anthropic"` uses the Anthropic API (needs `ANTHROPIC_API_KEY` or an `ant auth login` profile).
- `model` / `effort` default to `claude-haiku-5-5` / `medium`.

## Credits

The LinkedIn parser and the hidden-markup / invisible-character sanitising are
ported from [ai-job-search-dev/ai-job-search](https://github.com/ai-job-search-dev/ai-job-search)
(MIT, © 2026 Mads Lorentzen).
