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
- LinkedIn only (`jobs-filter linkedin-session`, not part of `fetch`): rounds 8-12 min
  apart, each with 2-3 random queries (next page, newest first) and 6-10 random detail
  fetches, until nothing new is left; then no LinkedIn until a random time 08:00-11:00 the
  next day. 9-18s between requests plus a 30-120s pause on ~1 in 5; no retries; the first
  429 / 403 / 999 / login-wall redirect stops it and starts a 24h cooldown.
  `jobs-filter schedule install --only linkedin` adds a launchd job that checks every 30 min
  and starts a session only when one is due.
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

## Web UI

Triage on the desktop or phone: ranked postings, Haiku's reasons and gaps, one-tap marking,
LinkedIn session status, Fetch / Rank buttons with live progress, and application drafts.

```sh
(cd frontend && npm install && npm run build)   # once, and after frontend changes
uv run jobs-filter schedule install --only ui   # always on: http://127.0.0.1:18780
```

`schedule install --only ui` adds the launchd agent `com.jobsfilter.ui`: it starts at login,
is restarted whenever it exits, and logs to `data/ui.log`. After pulling backend changes, restart
it with `launchctl kickstart -k gui/$(id -u)/com.jobsfilter.ui` (a frontend rebuild needs no
restart). `schedule status` shows both jobs; `schedule uninstall --only ui` removes it. To run it
by hand instead (stop the agent first, it holds the port): `uv run jobs-filter ui`.

- Desktop keys: `j`/`k` move, `a` applied, `i` interested, `x` not interested, `r` irrelevant,
  `n` note, `o` open the posting. Marking moves on to the next posting.
- Phone: tap a posting for a bottom sheet with large mark buttons, or swipe a row right
  (interested) / left (not interested).
- Fetch and Rank run on the server, so they keep going if the phone sleeps. They refuse to
  start while the same work is already running from the command line (pid locks in `data/`).
- Frontend dev: `cd frontend && npm run dev` proxies `/api` to a running `jobs-filter ui`.

**On your phone.** The server only listens on 127.0.0.1. With [Tailscale](https://tailscale.com)
on the Mac and the phone (same pattern as the lfm3 demos, which use port 8767):

```sh
/Applications/Tailscale.app/Contents/MacOS/Tailscale serve --bg --https=8780 http://127.0.0.1:18780
# -> https://<mac-name>.<tailnet>.ts.net:8780/   tailnet-only (off: ... serve --https=8780 off)
```

`--bg` makes it persistent: Tailscale restores it after reboots, and together with the launchd
agent above the UI is reachable whenever the Mac is on. Check with `... Tailscale serve status`.

Alternatively bind to the LAN with a token: `uv run jobs-filter ui --host 0.0.0.0 --token <secret>`,
then open `http://<mac-ip>:18780/?token=<secret>` once on the phone (it is remembered for 90 days).

## Application drafts

For a posting you marked **applied** or **interested**, the UI's "Draft resume edits + cover
letter" button runs one Claude call (`[applications]` in
`config.toml`, default Opus at high effort, via your subscription) and writes to
`data/applications/<id>/`:

- `cover-letter.md`: 250-300 words, forward-looking, no clichés or em-dashes.
- `resume-edits.md`: a tailored summary and rewrites of your existing bullets; stretches are flagged.
- `notes.md`: requirements vs. your evidence, honest gaps, things to confirm, and any number in
  the drafts that appears nowhere in your resume, profile, additional information or the posting.
- `resume.json`: only when the model judges it worth it, a tailored copy of your resume for this
  posting (its safe bullet rewrites, optionally the summary and a headline, items hidden / shown,
  sections reordered). Stretch rewrites are never applied. `notes.md` says why it did or didn't.

Above the button, **Additional information** takes your own context for that posting (a relevant
project, why this company, availability). It is saved to `data/applications/<id>/additional-info.md`
and only used the next time you press Draft / Redraft; saving it never starts a draft.

The model only sees your resume (`[applications] resume`), `profile.md`, that additional information
and the posting, and is told never to invent experience. Numbers in the drafts are checked against
the same four sources. Still, review everything before sending. Edits made in the UI are
saved in place; redrafting keeps the previous files as `.bak.md` / `.bak.json`.

## Resume

Your resume lives in `data/resume.json` as a [Reactive Resume](https://github.com/reactive-resume/reactive-resume)
JSON export (v5 shape), with the photo in `data/resume-photo.png` (both gitignored; paths under
`[applications]`). The **Resume** button in the UI edits it: basics, summary, every section's items
(fields, text with `- ` bullets, hide, reorder, add, delete) and section order, with a live preview.
Fields the editor doesn't know are kept as they are, so the file can go back into Reactive Resume.
Every save keeps the previous version in `data/resume-history/` (the last 20).

Each posting's drafts panel has a **Resume** tab for that posting's tailored copy: the one a draft
made, or one you start from the master by hand. Editing it never touches the master.

**PDF** exports print the same HTML template as the preview (modelled on Reactive Resume's "onyx"
layout, IBM Plex Serif) with your installed Google Chrome, as A4 pages or one free-form page
sized to the content. Drafting reads this JSON as your resume; `profile.md` stays the classifier's input.

Drafting only ever starts from that button. Marking a posting, fetching and ranking never
draft anything, and there is no command-line or chat path that does.

## Classifier

Configured under `[classifier]` in `config.toml`:
- `backend = "claude-cli"` uses your Claude subscription through headless `claude -p`
  (no tools, no MCP, no settings, empty working directory - the posting can only be read).
- `backend = "anthropic"` uses the Anthropic API (needs `ANTHROPIC_API_KEY` or an `ant auth login` profile).
- `model` / `effort` default to `claude-haiku-5-5` / `medium`.

## Credits

The resume's data model is Reactive Resume's (MIT, © Amruth Pillai); the template is a re-implementation of
its "onyx" layout. Bundled fonts: IBM Plex Serif (SIL OFL 1.1, `src/jobs_filter/resume_assets/fonts/OFL.txt`).
Contact icons are from [Lucide](https://lucide.dev) (ISC).

The web UI reuses the stack, design tokens and job-streaming pattern of the lfm3 demo app. Application-writing
guidance is adapted from the same upstream repo as the LinkedIn parser. The LinkedIn parser and the
hidden-markup / invisible-character sanitising are ported from [ai-job-search-dev/ai-job-search](https://github.com/ai-job-search-dev/ai-job-search)
(MIT, © 2026 Mads Lorentzen).
