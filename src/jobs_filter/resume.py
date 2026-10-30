"""Your resume as structured data: a Reactive Resume JSON export (v5 shape: basics, summary,
sections, customSections, metadata) kept in data/resume.json and edited in the UI.

- `to_text` turns it into the plain text the drafting prompt sees, with a short ref per item
  ("experience.1") so the model can point at what it rewrites;
- `apply_tailoring` makes a per-posting copy from a draft (summary, headline, safe bullet
  rewrites, hidden/shown items, section order); the master is never changed by a draft;
- `render_html` is one template modelled on Reactive Resume's "onyx" layout, and `render_pdf`
  prints it with your installed Google Chrome (A4 pages or one free-form page).

Fields this module doesn't know are carried through untouched, so the file can be imported
back into Reactive Resume. Its data model is Reactive Resume's (MIT, (c) Amruth Pillai).
"""

from __future__ import annotations

import base64
import copy
import html
import json
import re
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from .config import resolve

ASSETS = Path(__file__).parent / "resume_assets"
DEFAULT_ORDER = ["profiles", "summary", "education", "experience", "projects", "volunteer", "references",
                 "skills", "certifications", "awards", "languages", "interests", "publications"]
# The field that names an item, per section (first non-empty wins).
TITLE_FIELDS = ("company", "school", "name", "title", "network", "organization", "awarder", "issuer",
                "publisher", "language")
SUBTITLE_FIELDS = ("position", "area", "degree", "issuer", "awarder", "publisher", "username", "fluency",
                   "description_short", "location")
PAGES = ("a4", "free")


# -- files -------------------------------------------------------------------------------------

def master_path(cfg: dict[str, Any]) -> Path:
    return resolve(cfg.get("applications", {}).get("resume", "data/resume.json"))


def photo_path(cfg: dict[str, Any]) -> Path:
    return resolve(cfg.get("applications", {}).get("photo", "data/resume-photo.png"))


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())


def save(path: Path, data: dict[str, Any], keep: int = 20) -> None:
    """Write, keeping the previous version in <dir>/resume-history/ (the newest `keep`)."""
    if not isinstance(data.get("sections"), dict) or not isinstance(data.get("basics"), dict):
        raise ValueError("not a Reactive Resume JSON (needs basics and sections)")
    if path.exists():
        hist = path.parent / f"{path.stem}-history"
        hist.mkdir(exist_ok=True)
        path.rename(hist / f"{path.stem}.{datetime.now():%Y%m%d-%H%M%S-%f}.json")
        for old in sorted(hist.glob(f"{path.stem}.*.json"))[:-keep]:
            old.unlink()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False))


# -- rich text -------------------------------------------------------------------------------------

ALLOWED_TAGS = {"p", "ul", "ol", "li", "br", "strong", "b", "em", "i", "u", "s", "a", "code"}


class _Sanitizer(HTMLParser):
    """Keeps the few tags Reactive Resume's editor produces; everything else becomes text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in ALLOWED_TAGS:
            return
        if tag == "a":
            href = dict(attrs).get("href") or ""
            ok = re.match(r"(https?:|mailto:|tel:)", href)
            self.out.append(f'<a href="{html.escape(href)}">' if ok else "<a>")
        else:
            self.out.append("<br>" if tag == "br" else f"<{tag}>")

    def handle_endtag(self, tag: str) -> None:
        if tag in ALLOWED_TAGS and tag != "br":
            self.out.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        self.out.append(html.escape(data, quote=False))


def sanitize(fragment: str) -> str:
    s = _Sanitizer()
    s.feed(fragment or "")
    s.close()
    return "".join(s.out)


def html_to_lines(fragment: str) -> list[str]:
    """Rich text as lines: paragraphs as they are, list items prefixed with "- "."""
    text = re.sub(r"<br\s*/?>", "\n", fragment or "")
    text = re.sub(r"<li[^>]*>", "\n- ", text)
    text = re.sub(r"</(p|li|ul|ol)>", "\n", text)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    return [re.sub(r"\s+", " ", ln).strip() for ln in text.split("\n") if ln.strip() and ln.strip() != "-"]


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", text))).strip().lower()


# -- prompt text ------------------------------------------------------------------------------------

def section_order(data: dict[str, Any]) -> list[str]:
    pages = data.get("metadata", {}).get("layout", {}).get("pages") or []
    order = [k for p in pages for k in (*p.get("main", []), *p.get("sidebar", []))]
    custom = [c["id"] for c in data.get("customSections", []) if c.get("id")]
    return list(dict.fromkeys([*order, *DEFAULT_ORDER, *custom]))


def sections(data: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """(key, section) in layout order, summary excluded, custom sections included."""
    named = data.get("sections", {})
    custom = {c["id"]: c for c in data.get("customSections", []) if c.get("id")}
    return [(k, named.get(k) or custom[k]) for k in section_order(data) if k in named or k in custom]


def item_title(item: dict[str, Any]) -> str:
    return next((str(item[f]).strip() for f in TITLE_FIELDS if str(item.get(f) or "").strip()), "")


def section_title(key: str, sec: dict[str, Any]) -> str:
    return (sec.get("title") or "").strip() or key.replace("_", " ").title()


def to_text(data: dict[str, Any], include_hidden: bool = True) -> str:
    """The resume for a prompt. Each item gets a ref like [experience.1]; hidden items are marked."""
    b = data.get("basics", {})
    contact = [b.get("email"), b.get("phone"), b.get("location"), (b.get("website") or {}).get("url"),
               *(f"{c.get('text')} {c.get('link') or ''}".strip() for c in b.get("customFields", []))]
    out = [b.get("name", ""), b.get("headline", ""), " | ".join(c for c in contact if c)]
    summary = data.get("summary", {})
    if summary.get("content") and (include_hidden or not summary.get("hidden")):
        out += ["", "## Summary [summary]", *html_to_lines(summary["content"])]
    for key, sec in sections(data):
        items = [(i, it) for i, it in enumerate(sec.get("items", []), 1) if include_hidden or not it.get("hidden")]
        if not items or (sec.get("hidden") and not include_hidden):
            continue
        out += ["", f"## {section_title(key, sec)}" + (" (section hidden)" if sec.get("hidden") else "")]
        for i, it in items:
            parts = [item_title(it), *(str(it.get(f) or "").strip() for f in SUBTITLE_FIELDS),
                     str(it.get("period") or it.get("date") or "").strip()]
            head = " | ".join(dict.fromkeys(p for p in parts if p))
            flag = " (hidden in the master resume)" if it.get("hidden") else ""
            out.append(f"[{key}.{i}]{flag} {head}")
            if it.get("keywords"):
                out.append("  " + ", ".join(it["keywords"]))
            out += [f"  {ln}" for ln in html_to_lines(it.get("description", ""))]
    return "\n".join(x for x in out).strip()


# -- tailoring --------------------------------------------------------------------------------------

def _find(data: dict[str, Any], ref: str) -> dict[str, Any] | None:
    key, _, n = ref.strip("[] ").rpartition(".")
    sec = dict(sections(data)).get(key)
    if not sec or not n.isdigit() or not 1 <= int(n) <= len(sec.get("items", [])):
        return None
    return sec["items"][int(n) - 1]


def replace_line(fragment: str, original: str, rewrite: str) -> str | None:
    """Swap the paragraph / list item / <br> line whose text is `original`; None if absent."""
    want = _norm(original)
    if not want:
        return None
    # Smallest blocks first so "<li><p>x</p></li>" swaps the inner text only.
    for m in re.finditer(r"(<(p|li)[^>]*>)((?:(?!<(?:/?p|/?li|ul|ol)\b).)*?)(</\2>)", fragment, re.S):
        segs = re.split(r"(<br\s*/?>)", m.group(3))
        for j, seg in enumerate(segs):
            if _norm(seg) == want:
                segs[j] = html.escape(rewrite, quote=False)
                return fragment[:m.start(3)] + "".join(segs) + fragment[m.end(3):]
    return None


def apply_tailoring(master: dict[str, Any], draft: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """A per-posting copy of the master with the draft's changes; returns (copy, changes not applied)."""
    data = copy.deepcopy(master)
    t = draft.get("tailored_resume") or {}
    skipped: list[str] = []
    if t.get("headline"):
        data["basics"]["headline"] = t["headline"]
    if t.get("use_tailored_summary") and draft.get("tailored_summary"):
        data.setdefault("summary", {})["content"] = f"<p>{html.escape(draft['tailored_summary'], quote=False)}</p>"
    for b in draft.get("bullet_edits", []):
        if b.get("risk") != "safe":
            continue  # stretches stay in resume-edits.md for you to decide
        targets = [it for it in [_find(data, b.get("ref", ""))] if it] or [
            it for _, sec in sections(data) for it in sec.get("items", [])]
        for it in targets:
            new = replace_line(it.get("description", ""), b["original"], b["rewrite"])
            if new is not None:
                it["description"] = new
                break
        else:
            skipped.append(f"{b.get('ref') or '?'}: {b['original']}")
    for ref, hidden in [*((r, True) for r in t.get("hide", [])), *((r, False) for r in t.get("show", []))]:
        if (it := _find(data, ref)) is not None:
            it["hidden"] = hidden
        else:
            skipped.append(f"{'hide' if hidden else 'show'} {ref}: no such item")
    if order := [k for k in t.get("section_order", []) if k in section_order(data)]:
        pages = data.setdefault("metadata", {}).setdefault("layout", {}).setdefault("pages", [{"main": [], "sidebar": []}])
        rest = [k for k in pages[0].get("main", []) if k not in order]
        pages[0]["main"] = [*order, *rest]
        for p in pages[1:]:
            p["main"] = [k for k in p.get("main", []) if k not in order]
    return data, skipped


# -- rendering -----------------------------------------------------------------------------------------

# Lucide icons (ISC licence), stroke-only so `currentColor` tints them.
ICONS = {
    "mail": '<rect x="2" y="4" width="20" height="16" rx="2"/><path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7"/>',
    "phone": '<path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1'
             '-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91a16 16'
             ' 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7A2 2 0 0 1 22 16.92z"/>',
    "map-pin": '<path d="M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="3"/>',
    "globe": '<circle cx="12" cy="12" r="10"/><path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20"/>'
             '<path d="M2 12h20"/>',
    "github": '<path d="M15 22v-4a4.8 4.8 0 0 0-1-3.5c3 0 6-2 6-5.5.08-1.25-.27-2.48-1-3.5.28-1.15.28-2.35 0-3.5 0 0-1'
              ' 0-3 1.5-2.64-.5-5.36-.5-8 0C6 2 5 2 5 2c-.3 1.15-.3 2.35 0 3.5A5.403 5.403 0 0 0 4 9c0 3.5 3 5.5 6'
              ' 5.5-.39.49-.68 1.05-.85 1.65-.17.6-.22 1.23-.15 1.85v4"/><path d="M9 18c-4.51 2-5-2-7-2"/>',
    "linkedin": '<path d="M16 8a6 6 0 0 1 6 6v7h-4v-7a2 2 0 0 0-2-2 2 2 0 0 0-2 2v7h-4v-7a6 6 0 0 1 6-6z"/>'
                '<rect width="4" height="12" x="2" y="9"/><circle cx="4" cy="4" r="2"/>',
    "wrench": '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12'
              ' 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/>',
    "link": '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/>'
            '<path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>',
}


def _icon(name: str | None) -> str:
    key = {"envelope": "mail", "at": "mail", "map-pin-line": "map-pin"}.get(name or "", (name or "").removesuffix("-logo"))
    body = ICONS.get(key)
    if not body:
        return ""
    return ('<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
            f'stroke-linecap="round" stroke-linejoin="round">{body}</svg>')


def _fonts() -> str:
    faces = []
    for f in sorted((ASSETS / "fonts").glob("*.woff2")):
        _, weight, style = f.stem.rsplit("-", 2)
        data = base64.b64encode(f.read_bytes()).decode()
        faces.append(f"@font-face{{font-family:'IBM Plex Serif';font-weight:{weight};font-style:{style};"
                     f"src:url(data:font/woff2;base64,{data}) format('woff2')}}")
    return "\n".join(faces)


def _photo_uri(data: dict[str, Any], photo: Path | None) -> str | None:
    pic = data.get("picture") or {}
    if pic.get("hidden"):
        return None
    if photo and photo.exists():
        mime = "image/png" if photo.suffix.lower() == ".png" else "image/jpeg"
        return f"data:{mime};base64,{base64.b64encode(photo.read_bytes()).decode()}"
    url = pic.get("url") or ""
    return url if url.startswith(("data:image/", "https://")) else None


def _e(v: Any) -> str:
    return html.escape(str(v or "").strip())


def _link(url: str, text: str) -> str:
    if not url:
        return _e(text)
    href = url if re.match(r"(https?:|mailto:|tel:)", url) else f"https://{url}"
    return f'<a href="{_e(href)}">{_e(text or url)}</a>'


def _item(kind: str, it: dict[str, Any], level_style: str) -> str:
    period = str(it.get("period") or it.get("date") or "").strip()
    title = item_title(it)
    get = lambda f: str(it.get(f) or "").strip()  # noqa: E731
    if kind == "experience":
        name, right, sub, sub_right = get("company"), period, get("position"), get("location")
    elif kind == "education":
        name, right, sub, sub_right = get("school"), get("degree"), get("area"), period
    else:
        sub = next((get(f) for f in SUBTITLE_FIELDS if get(f) and get(f) != title), "")
        name, right, sub_right = title, period, ""
    bold = bool(name)
    if not name and sub:  # e.g. a second role at the same employer: the role leads, unbolded
        name, sub = sub, ""
        if not right:
            right, sub_right = sub_right, ""
    url = it.get("website") or it.get("url") or {}
    url = url.get("url", "") if isinstance(url, dict) else str(url)

    def row(left: str, rgt: str, cls: str = "row", left_html: str | None = None) -> str:
        return f'<div class="{cls}"><span>{left_html or _e(left)}</span><span class="right">{_e(rgt)}</span></div>'

    icon = _icon(it.get("icon")) if kind == "skills" else ""
    head = []
    if name or right:
        head.append(row(name, right, "row title" if bold else "row", icon + (_link(url, name) if url else _e(name))))
    if sub or sub_right:
        head.append(row(sub, sub_right))
    if kind == "education" and get("grade"):
        head.append(row(get("grade"), get("location")))
    if get("proficiency"):
        head.append(row(get("proficiency"), ""))
    body = ""
    if it.get("keywords"):
        body += f'<div class="keywords">{_e(", ".join(it["keywords"]))}</div>'
    if it.get("level"):
        dots = "".join(f'<span class="dot{" on" if i < int(it["level"]) else ""}"></span>' for i in range(5))
        body += f'<div class="level {level_style}">{dots}</div>'
    if it.get("description"):
        body += f'<div class="desc">{sanitize(it["description"])}</div>'
    return f'<div class="item">{"".join(head)}{body}</div>'


def render_html(data: dict[str, Any], page: str = "a4", photo: Path | None = None) -> str:
    if page not in PAGES:
        raise ValueError(f"page must be one of {PAGES}")
    meta = data.get("metadata", {})
    pg, design, typo = meta.get("page", {}), meta.get("design", {}), meta.get("typography", {})
    colors = design.get("colors", {})
    body_t, head_t = typo.get("body", {}), typo.get("heading", {})
    mx, my = pg.get("marginX", 14), pg.get("marginY", 12)
    gap_y = pg.get("gapY", 6)
    b = data.get("basics", {})

    contacts = []
    if b.get("email"):
        contacts.append(f'{_icon("mail")}{_link("mailto:" + b["email"], b["email"])}')
    if b.get("phone"):
        contacts.append(f'{_icon("phone")}{_link("tel:" + re.sub(r"[^+0-9]", "", b["phone"]), b["phone"])}')
    if b.get("location"):
        contacts.append(f'{_icon("map-pin")}{_e(b["location"])}')
    site = b.get("website") or {}
    if site.get("url"):
        contacts.append(f'{_icon("globe")}{_link(site["url"], site.get("label") or site["url"])}')
    for c in b.get("customFields", []):
        if c.get("text"):
            contacts.append(f'{_icon(c.get("icon")) or _icon("link")}{_link(c.get("link") or "", c["text"])}')
    if pg.get("hideIcons"):
        contacts = [re.sub(r'<svg class="icon".*?</svg>', "", c) for c in contacts]

    photo_uri = _photo_uri(data, photo)
    size = (data.get("picture") or {}).get("size", 80)
    img = f'<img class="photo" src="{photo_uri}" style="width:{size}pt" alt="">' if photo_uri else ""
    headline = f'<div class="headline">{_e(b["headline"])}</div>' if b.get("headline") else ""
    links = "".join(f"<span>{c}</span>" for c in contacts)
    header = (f'<header>{img}<div><h1>{_e(b.get("name"))}</h1>{headline}'
              f'<div class="contacts">{links}</div></div></header>')

    parts = [header]
    summary = data.get("summary") or {}
    order = section_order(data)
    named = dict(sections(data))
    for key in order:
        if key == "summary":
            if summary.get("content") and not summary.get("hidden") and html_to_lines(summary["content"]):
                parts.append(f'<section><h2>{_e(summary.get("title") or "Summary")}</h2>'
                             f'<div class="desc">{sanitize(summary["content"])}</div></section>')
            continue
        sec = named.get(key)
        if not sec or sec.get("hidden"):
            continue
        items = [it for it in sec.get("items", []) if not it.get("hidden")]
        if not items:
            continue
        kind = sec.get("type", key) if key not in data.get("sections", {}) else key
        level_style = design.get("level", {}).get("type", "circle")
        cols = max(1, int(sec.get("columns") or 1))
        parts.append(f'<section><h2>{_e(section_title(key, sec))}</h2>'
                     f'<div class="items" style="grid-template-columns:repeat({cols},1fr)">'
                     + "".join(_item(kind, it, level_style) for it in items) + "</div></section>")

    page_css = (f"@page{{size:A4;margin:{my}pt {mx}pt}} body{{margin:0}} "
                f"@media screen{{body{{padding:{my}pt {mx}pt}}}}" if page == "a4"
                else f"@page{{margin:0}} body{{margin:0;padding:{my}pt {mx}pt}}")
    custom_css = meta.get("css", {})
    css = f"""{_fonts()}
{page_css}
:root{{--primary:{colors.get('primary', '#dc2626')};--text:{colors.get('text', '#000')};--bg:{colors.get('background', '#fff')}}}
html{{background:var(--bg)}}
body{{color:var(--text);font-family:'{body_t.get('fontFamily', 'IBM Plex Serif')}','IBM Plex Serif',serif;
  font-size:{body_t.get('fontSize', 10)}pt;line-height:{body_t.get('lineHeight', 1.5)};font-weight:400;
  -webkit-print-color-adjust:exact;print-color-adjust:exact}}
main{{max-width:{595.92 - 2 * mx if page == 'free' else 10000}pt;margin:0 auto}}
a{{color:inherit;text-decoration:underline;text-underline-offset:2px}}
header{{display:flex;align-items:center;gap:{pg.get('gapX', 4) * 4}pt;padding-bottom:{gap_y * 1.5}pt;
  border-bottom:1px solid var(--primary);margin-bottom:{gap_y}pt}}
.photo{{display:block;height:auto;object-fit:cover}}
h1{{font-family:'{head_t.get('fontFamily', 'IBM Plex Serif')}','IBM Plex Serif',serif;font-weight:600;
  font-size:{head_t.get('fontSize', 14) * 1.15:.1f}pt;line-height:1.3;margin:0 0 {gap_y}pt}}
.headline{{margin:-{gap_y / 2}pt 0 {gap_y}pt}}
.contacts{{display:flex;flex-wrap:wrap;column-gap:12pt;row-gap:2pt}}
.contacts span{{display:inline-flex;align-items:center;gap:4pt}}
.icon{{width:1em;height:1em;color:var(--primary);flex:none}}
.row .icon{{vertical-align:-.12em;margin-right:4pt}}
section{{margin-top:{gap_y}pt}}
h2{{color:var(--primary);font-weight:600;font-size:{body_t.get('fontSize', 10) * 1.1:.1f}pt;margin:0 0 {gap_y / 2}pt;
  break-after:avoid}}
.items{{display:grid;column-gap:12pt;row-gap:{gap_y * 1.4}pt}}
.item{{break-inside:avoid}}
.row{{display:flex;justify-content:space-between;gap:12pt}}
.row .right{{text-align:right;white-space:nowrap}}
.row.title>span:first-child{{font-weight:500}}
.desc p{{margin:0}} .desc ul,.desc ol{{margin:{gap_y / 2}pt 0;padding-left:13pt}}
.desc li{{margin:0 0 {gap_y / 3}pt;padding-left:2pt}} .desc li p{{margin:0}}
.desc>p+p{{margin-top:{gap_y / 2}pt}} .row+.desc,.keywords+.desc{{margin-top:{gap_y / 3}pt}}
.keywords{{opacity:.8}}
.level{{display:flex;gap:4pt;margin-top:4pt}}
.dot{{flex:none;width:7pt;height:7pt;border-radius:50%;border:1px solid var(--primary)}}
.level.square .dot,.level.rectangle .dot{{border-radius:1pt}}
.dot.on{{background:var(--primary)}}
{custom_css.get('value', '') if custom_css.get('enabled') else ''}
"""
    title = f"{b.get('name') or 'Resume'}"
    return (f'<!doctype html><html lang="{_e(pg.get("locale", "en"))}"><head><meta charset="utf-8">'
            f"<title>{_e(title)}</title><style>{css}</style></head><body><main>{''.join(parts)}</main></body></html>")


CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")


def render_pdf(html_text: str, page: str = "a4") -> bytes:
    """Print with the installed Google Chrome (via Playwright, no browser download)."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        try:
            tab = browser.new_page(viewport={"width": 794, "height": 1123})  # A4 at 96 dpi
            tab.set_content(html_text, wait_until="load")
            tab.evaluate("document.fonts.ready")
            if page == "a4":
                return tab.pdf(prefer_css_page_size=True, print_background=True)
            height = tab.evaluate("Math.ceil(document.documentElement.getBoundingClientRect().height)")
            return tab.pdf(width="210mm", height=f"{height + 2}px", print_background=True)
        finally:
            browser.close()


def pdf_name(data: dict[str, Any], company: str | None = None) -> str:
    """ASCII only: it goes into a Content-Disposition header."""
    clean = lambda v: re.sub(r"\s+", " ", re.sub(r"[^A-Za-z0-9 .&-]+", "", v or "")).strip()  # noqa: E731
    name = clean(data.get("basics", {}).get("name")) or "Resume"
    tail = f" - {clean(company)}" if clean(company) else ""
    return f"{name} Resume{tail}.pdf"
