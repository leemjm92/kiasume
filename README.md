# Kiasumé

*Kiasu* (Singlish: afraid of missing out) + *résumé*. It watches Singapore's job boards so you don't
miss a posting, ranks every one against your profile, and tailors your résumé and cover letter for the
ones worth applying to.

> **Personal software, written entirely by Claude.** I built this for my own job search by directing
> [Claude Code](https://claude.com/claude-code); I did not actively review the code. It is shared as is:
> **issues and pull requests will not be addressed.** Fork it and customise it with your own agent
> subscription as you need. MIT licensed, see [LICENSE](LICENSE).

Under the hood: it collects Singapore job postings from a few sources, politely, and rates each one
against each person's profile with Claude.

```
sources ──list──> rule filters ──detail──> dedupe ──> SQLite ──> Claude ──> markdown digest
```

| Source | How | Notes |
|---|---|---|
| `mcf` - MyCareersFuture | JSON API used by its website | Best SG coverage; structured salary, skills, level |
| `careers_gov` - Careers@Gov | Home page's embedded job list + JSON-LD on each job page | `robots.txt` disallows `/api/`, so it's never called |
| `workday` - Public Service (Workday) | JSON API behind the public service Workday careers site: keyword search + one detail per posting | Statutory boards and polytechnics (LTA, IMDA, MAS, EMA, JTC, HPB, ...), many not on Careers@Gov. Search terms in `[sources.workday]` plus every user's; the twin of a Careers@Gov posting is kept as a duplicate |
| `ats` - company boards | Greenhouse / Lever / Ashby public APIs | One request per company; edit the list in `config.toml`. Overseas *remote* roles are kept if the description doesn't restrict hiring to other countries |
| `linkedin` - guest endpoints | Logged-out search + detail HTML | Disallowed by LinkedIn's robots.txt and ToS; enabled by explicit opt-in with very conservative limits (below). Never uses your account |

## Politeness

All HTTP goes through `src/kiasume/http.py`:
- robots.txt (and Crawl-delay) is honoured, unless a source opts out explicitly
- per-host minimum interval + jitter (`[rate_limit]`, per-host overrides)
- hard per-host request budget per run
- retries on 429/5xx with `Retry-After` and capped exponential backoff
- a 403 / 999 (blocked), or 3 consecutive 429s, stops all traffic to that host for the rest of the run
- LinkedIn only (`kiasume linkedin-session`, not part of `fetch`): rounds 8-12 min
  apart, each with 2-3 random queries (next page, newest first) and 6-10 random detail
  fetches, until nothing new is left; then no LinkedIn until a random time 08:00-11:00 the
  next day. 9-18s between requests plus a 30-120s pause on ~1 in 5; no retries; the first
  429 / 403 / 999 / login-wall redirect stops it and starts a 24h cooldown.
  `kiasume schedule install --only linkedin` adds a background job that checks every 30 min
  and starts a session only when one is due.
- postings already in the DB are never re-fetched; detail fetches are capped per run
  (`max_details_per_run`) and the rest are picked up on the next run

## First clone

Runs on macOS, Linux and Windows. The installer does everything below: it installs what's missing
(git, [uv](https://docs.astral.sh/uv/), [Claude Code](https://claude.com/claude-code), Google Chrome),
asking before each and going through sudo or Windows' permission prompt where admin rights are
needed; clones the latest release into `~/kiasume`; downloads that release's prebuilt web UI (no
Node.js needed); asks for your profile id and a password; logs you in to Claude; checks the sources
and starts the UI.

```sh
# macOS / Linux
curl -fsSL https://raw.githubusercontent.com/leemjm92/kiasume/main/install.sh | bash
```

```powershell
# Windows (PowerShell)
irm https://raw.githubusercontent.com/leemjm92/kiasume/main/install.ps1 | iex
```

From a clone, `./install.sh` or `.\install.ps1` sets up that clone. Run the installer again to update:
it offers the newest release when the clone has no local changes. `--help` lists the options
(`--dir`, `--profile`, `--yes`, `--no-start`; on Windows `-Dir`, `-ProfileId`, `-Yes`, `-NoStart`).

To do it by hand instead, you need:

- [uv](https://docs.astral.sh/uv/); it installs Python 3.12+ itself. macOS / Linux:
  `curl -LsSf https://astral.sh/uv/install.sh | sh`; Windows (PowerShell):
  `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
- the web UI: unzip `kiasume-frontend.zip` from the [release](https://github.com/leemjm92/kiasume/releases)
  you checked out into `frontend/dist`, or build it with Node.js 20+ (below)
- [Claude Code](https://claude.com/claude-code), logged in (`claude auth login`). Ranking, drafting and
  resume import all run `claude -p` on your Claude subscription; no API key needed. On Windows use the
  native installer (`claude.exe`), not the npm package
- Google Chrome, for resume and cover-letter PDFs, in its standard place (macOS `/Applications`, Linux
  `/opt/google/chrome`, Windows the normal installer). Without it (Linux on ARM has no Chrome) PDFs
  use Playwright's Chromium: `uv run playwright install chromium`
- Optional: [Tailscale](https://tailscale.com), to use the UI from your phone

Or open the repo in Claude Code (`cd kiasume && claude`) and say **"set me up"**. By hand:

```sh
git clone https://github.com/leemjm92/kiasume.git && cd kiasume
uv sync
(cd frontend && npm install && npm run build)   # or the release zip; PowerShell: cd frontend; npm install; npm run build; cd ..

# 1. Who you are on this machine (gitignored). Pick a short lowercase id, e.g. "alex"; it can't easily change later.
cp config.local.example.toml config.local.toml       # then set [users] admin (PowerShell: copy)

# 2. Create your profile and set its password (this also creates data/jobs.db).
uv run kiasume user passwd

# 3. Check every source answers.
uv run kiasume health

# 4. The web UI, always on at http://127.0.0.1:18780.
uv run kiasume schedule install --only ui
```

Then open http://127.0.0.1:18780 and log in with the password from step 2. Onboarding takes about ten
minutes, the same one invited profiles get:

1. **Resume**: upload your resume PDF; Claude transcribes it into the structured resume (photo included).
2. **Check it** against the PDF and fix anything it misread.
3. **About you**: a few questions (what you want next, what to avoid, location and remote).
4. **Your setup**: review the drafted profile (what the ranking reads), search terms, title keywords and
   company boards (each board is looked up first).

Everything stays editable under **Settings**. Then press **Fetch** and **Rank** (or
`uv run kiasume run`) for your first batch.

The first start makes you the admin under the id in `config.local.toml`. With no resume there yet, you
get onboarding, and your search terms live in your settings. The search terms and title filters in
`config.toml` belong to the original author's setup and don't apply to you. The shared list of
company boards in `config.toml` is fetched for everyone, plus the boards you pick. To change anything
else (models, rate limits) on your machine only, override that table in `config.local.toml`; lists there
replace the ones in `config.toml`, so `git pull` never conflicts with your choices.

**What stays on your machine.** Everything personal is gitignored: `profile.md`, `config.local.toml`, and
`data/` (the job database, your resume, applications, Claude sessions, logs, the login secret). Keep it
that way if you share your fork: don't `git add -f` anything under `data/`.

### LinkedIn: use at your own risk

The LinkedIn source scrapes LinkedIn's logged-out job pages. LinkedIn's robots.txt and User Agreement
forbid this, so it is not really legal to run. Use it at your own risk. It never logs in or touches your
account. It is heavily throttled so your home IP doesn't get flagged: one session a day made of small rounds
8-12 min apart (2-3 searches and 6-10 job pages each), 9-18 s between requests, no retries, and a 24 h back-off on the first sign of
rate limiting or blocking (details under [Politeness](#politeness)).

It is off by default, and it never runs as part of `fetch` / `run`. To opt in, switch it on in
`config.local.toml` and install its schedule:

```toml
[sources.linkedin]
enabled = true
```

```sh
uv run kiasume schedule install --only linkedin   # checks every 30 min, starts a session when one is due
uv run kiasume schedule uninstall --only linkedin # opt out again (and remove enabled = true)
```

Don't loosen its limits.

### Talking to it through Claude Code

Open Claude Code in the repo and ask in plain words, for example:

- "find new jobs" or `/scrape`: fetch, rank and summarise the strong matches (`.claude/skills/scrape`)
- "show me mcf:<id>", "mark it not interested: pure sales": marks are fed back into future rankings
- "why did this one score low?", "tighten my profile so it rates down pure research roles"
- "add Stripe's job board", "search for 'platform engineer' on MyCareersFuture too"

Claude only drafts resumes and cover letters from the UI (the Draft button, or marking a posting
interested there), never from chat. Postings are treated as untrusted text.

## Use

```sh
uv run kiasume fetch                 # collect new postings
uv run kiasume classify --limit 50   # rate pending postings
uv run kiasume report --days 1       # digest of strong/maybe -> data/reports/YYYY-MM-DD.md
uv run kiasume run                   # all three

uv run kiasume show mcf:<uuid>                         # inspect one posting
uv run kiasume mark mcf:<uuid> not_interested --note "pure sales"   # calibrate
uv run kiasume refilter              # after editing filters: re-check stored rejects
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
uv run kiasume schedule install --only ui   # always on: http://127.0.0.1:18780
```

`schedule install --only ui` adds a background job that starts at login, is restarted when it
exits, and logs to `data/ui.log`: a launchd agent `com.kiasume.ui` on macOS, a systemd user service
`kiasume-ui.service` on Linux, a Task Scheduler task `\kiasume\ui` on Windows (run windowless with
the project's `pythonw.exe`, so `uv sync` first). After pulling backend changes, restart it with
`uv run kiasume schedule restart --only ui` (a frontend rebuild needs no restart). `schedule status`
shows both jobs; `schedule uninstall --only ui` removes it. To run it by hand instead (stop the job
first, it holds the port): `uv run kiasume ui`.

On Linux, systemd user services run only while you are logged in; to keep them up after logout and
from boot, run `loginctl enable-linger $USER` once. On Windows, Task Scheduler restarts the UI only
when it exits with an error; if it has stopped, `schedule restart --only ui` or logging in again
starts it.

- Desktop keys: `k` down, `j` up; `q` applied (opens the [Applied dialog](#after-you-applied)),
  `w` interested, `e` considering, `r` not interested, `t` irrelevant (best to worst); `n` note,
  `o` open the posting. Marking moves on to the next posting.
- Phone: tap a posting for a full-screen view with large mark buttons, or swipe a row right
  (interested) / left (not interested).
- **Filters**, each labelled: fit (the ⓘ explains Strong / Maybe / Weak / No), **role type** (any
  number of them), **employer** (government: Careers@Gov, the public service Workday site, or an
  employer seen there, such as GovTech on MCF; or private), source, work mode and posted date. A
  filter changed from its default is tinted. On a phone, all but fit and search open from Filters.
- **Sort** by best match, **closing soon** (soonest closing date first; postings without one, or
  already closed, go last) or **newest** (posted date, else first seen), and narrow to **posted this
  week**. Rows show "Closes in N d" from two weeks out (amber inside a week), else "New" for a
  posting from the last 7 days. Closing dates come from Careers@Gov, MyCareersFuture (older MCF
  postings get theirs the next time a fetch lists them) and postings added by hand.
- **Add posting** (top row) takes a job you found elsewhere: paste the link, the posting's
  text, or both. The link is fetched once through the same polite client as the sources (robots.txt
  and rate limits apply, so a LinkedIn job page, which its robots.txt disallows, or any page behind a
  login asks for the text instead); the page's schema.org JobPosting is used when it has one. Claude
  (`[manual_posting]`, default Haiku at low effort) reads it into title, company, location,
  description, posted / closing date and salary, treating it as untrusted data. It is saved as source
  "Added by hand" and ranked for you straight away. If the app already has the posting (same link, or
  same company and title from any source) nothing is added and that one opens. A posting you add is
  ranked only for you.
- **Capture LinkedIn as you browse, import the zip.** With the browser extension (`extension/`) loaded,
  every LinkedIn job you open (a `/jobs/view/<id>` page, or the detail pane of a search with
  `?currentJobId=`) is kept in the browser once its description has loaded: title, company, the
  location / posted / applicants line, the description, and when. Opening it again overwrites it.
  The description includes any part a "…see more" clamp hides, and after it "More details from the
  page:" (pay, skills, about the company, the hiring team) when the page shows them. On LinkedIn
  layouts without the known class names it falls back to the block under the "About the job" heading,
  also inside open shadow roots. The capture shortcut (`Alt/Option+Shift+K` unless changed under the
  popup's Settings) adds the job on screen at once. When it can't, the toast says why, the page's
  console logs `[kiasume] nothing captured (step: …)`, and the popup shows the last failure with
  **Copy details** (the failed step, selector counts and headings, no description text) to send with
  a bug report. `node extension/test/run.mjs` (also run by pytest) checks capture against made-up
  LinkedIn pages in headless Chrome.
  The extension only reads what you have open: it never clicks, scrolls, navigates or fetches, so
  LinkedIn sees nothing but your own browsing. The toolbar badge counts them; the popup's **Export
  zip** downloads them all as `kiasume-YYYYMMDD-HHMM.zip` (`manifest.json` plus
  `postings/<id>.json`) and **Clear** forgets them. In Add posting, **Import extension export
  (.zip)** stores each one as a LinkedIn posting (the same row the LinkedIn source would make)
  without a Claude parse, skips the ones the app already has (same id or link, or same company and
  title from any source), and ranks the new ones for you, then shows added / already there / failed
  / ranked. You can close the dialog meanwhile, or **Stop** the ranking (what is saved stays). The zip is checked as untrusted data: at most 25 MB and 2,000 postings, only those file
  names, every field validated.
- Fetch and Rank run on the server, so they keep going if the phone sleeps. They refuse to
  start while the same work is already running from the command line (pid locks in `data/`).
- Random use of the UI on made-up data, to find what the tests don't think of ([Bombadil](https://github.com/antithesishq/bombadil)):
  `npm install --no-save --prefix e2e/bombadil @antithesishq/bombadil@0.9.0`, then `./e2e/bombadil/run.sh`
  (about a minute, macOS / Linux). It never touches `data/`, job sites or the real `claude`. By hand
  only, not in CI; what it checks is in `e2e/bombadil/kiasume.bombadil.ts`.
- Frontend dev: `cd frontend && npm run dev` proxies `/api` to a running `kiasume ui`.
- Checks: CI runs the tests and installers on Linux and Windows. On a Mac, `git config core.hooksPath
  .githooks` once, and each `git push` first runs `scripts/check.sh` on the commits it sends, in a
  temporary worktree: the installer, the tests and the frontend build, then the background jobs
  installed, restarted and removed through launchd, as CI does elsewhere. That step needs port
  18780; if one of your own always-on agents holds it, `git config kiasume.check.pause <its launchd
  label>` and the check stops it for that step and starts it again after. It won't run if Kiasumé's
  background jobs are really installed on that Mac. `git push --no-verify` skips the check.

**Browser extension.** `extension/` is a Chrome extension that does Add posting from the page
you are looking at, LinkedIn included. Load it once: `chrome://extensions` → Developer mode →
Load unpacked → pick the `extension` folder (pin it; `Alt+Shift+J` opens it). On a job page, open
it: it reads the title, company, link and posting text from the tab (LinkedIn's job panel, a page's
schema.org JobPosting, else the page's main content; text you have selected wins), lets you fix
them, and sends them to the running UI at http://127.0.0.1:18780 as you (log in there first). The
server stores the link but never fetches it, since the browser already has the page; Claude
reads the text as untrusted data and the posting is ranked as with Add posting, with
"Open in Kiasumé" taking you to it. The extension makes no requests to job sites: it only reads
the tab you opened it on, when you open it. For the UI behind Tailscale or `--token`, set the
address (and token) under the popup's Settings.

On LinkedIn jobs pages the extension also keeps each job you open (see the zip export and import
above). To add the job on screen at once, press the capture shortcut (default `Option+Shift+K`;
change it under the popup's Settings): a check-mark toast on the page confirms it. It only reads
the page you are on.

**On your phone.** The server only listens on 127.0.0.1. With [Tailscale](https://tailscale.com)
on this machine and the phone (shown for macOS; elsewhere the command is just `tailscale`):

```sh
/Applications/Tailscale.app/Contents/MacOS/Tailscale serve --bg --https=8780 http://127.0.0.1:18780
# -> https://<mac-name>.<tailnet>.ts.net:8780/   tailnet-only (off: ... serve --https=8780 off)
```

`--bg` makes it persistent: Tailscale restores it after reboots, and together with the background
job above the UI is reachable whenever the machine is on. Check with `... Tailscale serve status`.

Alternatively bind to the LAN with a token: `uv run kiasume ui --host 0.0.0.0 --token <secret>`,
then open `http://<mac-ip>:18780/?token=<secret>` once on the phone (it is remembered for 90 days).

## Profiles

Several people can use one install. Postings are fetched once for everyone; each person has their
own ranking (against their own profile), marks, notes, resume, applications and Claude sessions,
under `data/users/<id>/`. Everyone's ranking and drafting runs on this machine's Claude subscription.

- The **admin** (`[users] admin`, set in `config.local.toml`) is the first user. On a fresh install
  they onboard like everyone else and keep their search setup in Settings. An admin carried over from
  the single-user setup keeps their search terms and title filters in `config.toml`. The admin's password is set on the host machine only:
  `uv run kiasume user passwd` (also for resets).
- **New profiles** join with a one-time setup link (Settings → Profiles → New setup link, or
  `uv run kiasume user invite`; valid 7 days). Onboarding: set a password, upload a resume PDF
  (Claude transcribes it into the structured resume, photo included), check it against the PDF,
  answer a few questions, then review the drafted profile, search terms, title keywords and company
  boards (each board is looked up first). All of it stays editable under Settings.
- **Forgot password**: a non-admin profile can set a new one from the login screen (the UI is
  tailnet-only). Passwords are stored as salted scrypt hashes; logins are signed cookies (30 days)
  that stop working when the password changes.
- **Fetching** merges everyone's search terms and company boards. A posting is kept if anyone's
  title keywords keep it, and each person only ranks and sees postings their own keywords keep.
  LinkedIn stays one slow session a day; its rounds take turns between people's search terms.
- The CLI acts for the admin unless given `--user <id>` (`classify`, `report`, `mark`, `show`);
  `uv run kiasume user list` shows the profiles.

The first start with profiles turns the single-user setup into the admin: marks and rankings are
copied to them (the old columns stay), and `data/resume.json`, the photo, `data/applications/`
and `data/resume-history/` move into `data/users/<admin>/`; `profile.md` is copied there and that
copy is the one used from then on.

## Applications

A posting you marked **applied** or **interested** gets an application page (**Open application**
in the posting, or `/apply/<id>`). Its **Draft** button runs one Claude call (`[applications]` in
`config.toml`, default Opus at high effort, via your subscription) in a named Claude session and
writes to `data/users/<you>/applications/<id>/`:

- proposed **resume changes** for this posting (reworded lines, new lines, fields, items or sections
  hidden / shown, section order), each with a reason; stretches are flagged;
- `cover-letter.md`: 250-350 words. The role first; one project in depth (what it was, how it was
  measured); a bridge to this employer and bullets on where the rest of your work applies; a
  two-sentence close around a question. Short sentences without comma chains, no praise for the
  employer, no clichés or em-dashes;
- `notes.md`: requirements vs. your evidence, honest gaps, things to confirm, and any number in
  the drafts that appears nowhere in your resume, profile, additional information or the posting.

**Review on the resume itself.** The page shows your resume with the pending changes inline
(red = removed, green = added). Click a change to accept or reject it there, or use the list beside
it (one by one, or Accept all / Reject all). Accepted changes go into the posting's own copy,
`resume.json`; your master resume is never changed. **Edit by hand** (open by default) edits that copy
directly, and pending changes follow along; one whose line you have since rewritten says so.

**Ask Claude.** Click any line to leave a comment on it; add an instruction if you like ("shorter
summary", "rewrite the letter's opening"), then **Send to Claude**. That resumes the session that
wrote the draft (`claude -p --resume`, sessions kept in `data/claude-sessions/`), so it has the whole
context; the reply replaces the pending changes and can rewrite the cover letter when asked.
If the session is gone, a new one starts with the posting and your current resume.

**Additional information** (top of the page) is your own context for the posting (a relevant
project, why this company, availability), saved to `additional-info.md` and used by the next draft
or revision; facts in it count like your resume.

**Your writing style** lives in `data/users/<you>/writing-style.md`: how to describe your work
(scope, your share of team projects, terms you prefer), wording you like and letters you were
happy with. Every draft's prompt includes it, ahead of the defaults above; facts in it count like
your resume. Edit it as you learn what works.

The model only sees your resume, `profile.md`, your writing style, that additional information and
the posting, and is told never to invent experience. Still, review everything before sending. Redrafting starts a new
session and keeps the previous files as `.bak` copies.

**Discard draft** (next to Redraft) starts over. **Reset resume only** moves the posting's resume copy,
its pending changes and the Claude session aside, so the next draft or revision starts a new session
from your master resume; the cover letter, notes, comments and additional information stay.
**Discard whole draft** moves the posting's whole folder, and the posting shows as not drafted.
Nothing is deleted: both go to `data/users/<you>/applications-discarded/<id>.<time>/`.

**Marking a posting interested in the app drafts it in the background** (once: not when it already
has a draft or one is running), so the application is ready when you open it. At most
`parallel_drafts` (default 2) Opus drafts run at once; the rest wait, and one you un-mark while it
waits is skipped. `auto_draft = false` under `[applications]` turns this off. Otherwise drafting
starts only from the Draft button: marking anything else, fetching and ranking never draft, and
marks from the command line or chat never do either.

### After you applied

**Applied** (in the posting, on its application page, or `q`) opens a dialog, drafted or not: the
date you applied (default today), a note, the resume you sent (this posting's copy if it has one, or
your master) and the cover letter (the drafted `cover-letter.md`, a PDF you upload, or none). It
records the application, marks the posting applied and keeps what you sent in
`applications/<id>/sent/<time>/`: `resume.pdf` (A4, printed like the PDF export, plus the
`resume.json` it came from) and `cover-letter.pdf` (the drafted letter set in the resume's font, or
your upload as is). The posting and its application page link to these files. Applying again
changes the date and note and keeps another snapshot; Discard draft never moves `sent/`. Marking a
posting applied any other way (the command line) records today as the date, without files. Un-marking
asks first and keeps the timeline.

The **Applications** tab (next to Jobs, `/applications`) is the tracker, laid out for updating from
your phone as the emails come in:

- **Pipeline**: your applications grouped by stage - offer, interview, assessment, acknowledged,
  applied, no reply, then the finished ones (accepted, declined, rejected, withdrawn) folded away.
  Each row shows how long since anything happened; tap it for the timeline and the likely next steps
  (acknowledged, assessment, next interview, offer, rejected, withdrawn; accepted / declined after an
  offer), each a date (default today) and an optional note. Interviews are numbered, a rejection
  records the stage it came at, and any event can be edited or deleted.
- **No reply** isn't something you log: an application still at applied or acknowledged moves there
  once `no_reply_days` (21) have passed since its last event and, if the posting has a closing date
  (Careers@Gov and MyCareersFuture postings do, and ones you add when they state it),
  `after_closing_days` (28) since it closed, whichever is later. Logging anything clears it. An
  application waiting on the employer that long (interviews included) gets an amber edge: worth a
  follow-up. Both numbers are under `[tracker]` in `config.toml`.
- **Analytics**: the funnel (applied → any response → assessment or interview → offer → accepted),
  applications per week, then response and interview rates by the classifier's score band (75-100,
  50-74, 25-49, 0-24), by source and by role type, and the median days to a first reply for
  government (Careers@Gov, the public service Workday site, or an employer seen there) vs. private
  employers.

The first start with the tracker gives every posting already marked applied an "applied" event
dated from its mark (once).

## Resume

Your resume lives in `data/users/<you>/resume.json` as a [Reactive Resume](https://github.com/reactive-resume/reactive-resume)
JSON export (v5 shape), with the photo next to it (both gitignored). The **Resume** button in the UI edits it: basics, summary, every section's items
(fields, text with `- ` bullets, hide, reorder, add, delete) and section order, with a live preview.
Fields the editor doesn't know are kept as they are, so the file can go back into Reactive Resume.
Every save keeps the previous version in `resume-history/` next to it (the last 20).

**PDF** exports print the same HTML template as the preview (modelled on Reactive Resume's "onyx"
layout, IBM Plex Serif) with your installed Google Chrome, as A4 pages or one free-form page
sized to the content; on an application page the PDF is that posting's copy with accepted changes.
Drafting reads this JSON as your resume; your profile (Settings) stays the classifier's input.

## Classifier

Configured under `[classifier]` in `config.toml`:
- `backend = "claude-cli"` uses your Claude subscription through headless `claude -p`
  (no tools, no MCP, no settings, empty working directory - the posting can only be read).
- `backend = "anthropic"` uses the Anthropic API (needs `ANTHROPIC_API_KEY` or an `ant auth login` profile).
- `model` / `effort` default to `claude-haiku-5-5` / `medium`.

## Credits

The resume's data model is Reactive Resume's (MIT, © Amruth Pillai); the template is a re-implementation of
its "onyx" layout. Bundled fonts: IBM Plex Serif (SIL OFL 1.1, `src/kiasume/resume_assets/fonts/OFL.txt`).
Contact icons are from [Lucide](https://lucide.dev) (ISC).

From [ai-job-search-dev/ai-job-search](https://github.com/ai-job-search-dev/ai-job-search) (MIT, © 2026 Mads Lorentzen):
the LinkedIn parser and the hidden-markup / invisible-character sanitising are ported from it, and the
application-writing guidance (backtrack test, no clichés, forward-looking letter, word budget) is adapted
from its job-application-assistant skill.
