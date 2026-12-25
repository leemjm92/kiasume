"""Your resume as structured data: a Reactive Resume JSON export (v5 shape: basics, summary,
sections, customSections, metadata) kept in data/resume.json and edited in the UI.

- `to_text` turns it into the plain text the drafting prompt sees, with a short ref per item
  ("experience.1") so the model can point at what it rewrites;
- `apply_tailoring` makes a per-posting copy from a draft (summary, headline, safe bullet
  rewrites, hidden/shown items, section order); the master is never changed by a draft;
- `render_html` is one template modelled on Reactive Resume's "onyx" layout, and `render_pdf`
  prints it with your installed Google Chrome (A4 pages or one free-form page);
- `letter_html` lays out a cover letter's markdown in the same font, for the same printer.

Fields this module doesn't know are carried through untouched, so the file can be imported
back into Reactive Resume. Its data model is Reactive Resume's (MIT, (c) Amruth Pillai).
"""

from __future__ import annotations

import base64
import html
import json
import logging
import os
import re
import sys
import threading
from datetime import datetime
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from .config import resolve

log = logging.getLogger(__name__)

ASSETS = Path(__file__).parent / "resume_assets"
DEFAULT_ORDER = ["profiles", "summary", "education", "experience", "projects", "volunteer", "references",
                 "skills", "certifications", "awards", "languages", "interests", "publications"]
# The field that names an item, per section (first non-empty wins).
TITLE_FIELDS = ("company", "school", "name", "title", "network", "organization", "awarder", "issuer",
                "publisher", "language")
SUBTITLE_FIELDS = ("position", "area", "degree", "issuer", "awarder", "publisher", "username", "fluency",
                   "description_short", "location")
PAGES = ("a4", "free")

# The UI answers requests on many threads. Resume and application files are read and written under this
# lock, and a read-change-write holds it throughout, or two quick clicks would undo each other.
LOCK = threading.RLock()


# -- files -------------------------------------------------------------------------------------

def master_path(cfg: dict[str, Any]) -> Path:
    return resolve(cfg.get("applications", {}).get("resume", "data/resume.json"))


def photo_path(cfg: dict[str, Any]) -> Path:
    return resolve(cfg.get("applications", {}).get("photo", "data/resume-photo.png"))


def load(path: Path) -> dict[str, Any]:
    with LOCK:
        return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, data: dict[str, Any], keep: int = 20) -> None:
    """Write, keeping the previous version in <dir>/resume-history/ (the newest `keep`)."""
    if not isinstance(data.get("sections"), dict) or not isinstance(data.get("basics"), dict):
        raise ValueError("not a Reactive Resume JSON (needs basics and sections)")
    with LOCK:
        if path.exists():
            hist = path.parent / f"{path.stem}-history"
            hist.mkdir(exist_ok=True)
            path.replace(hist / f"{path.stem}.{datetime.now():%Y%m%d-%H%M%S-%f}.json")
            for old in sorted(hist.glob(f"{path.stem}.*.json"))[:-keep]:
                old.unlink()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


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


# -- description lines ----------------------------------------------------------------------------
# A description as a list of lines: ("p", html) starts a paragraph, ("pbr", html) continues it after
# a <br>, ("ul" | "ol", html) is a list item. Rebuilding gives Reactive Resume's own markup back.

Block = tuple[str, str]
_BLOCK = re.compile(r"<p(?:\s[^>]*)?>(.*?)</p>|<(ul|ol)(?:\s[^>]*)?>(.*?)</\2>", re.S)


def parse_blocks(fragment: str) -> list[Block] | None:
    """None if the markup is something this doesn't model (nested lists, tables...)."""
    s = (fragment or "").strip()
    if not s:
        return []
    if not s.startswith("<"):
        s = f"<p>{s}</p>"
    out: list[Block] = []
    pos = 0
    for m in _BLOCK.finditer(s):
        if s[pos:m.start()].strip():
            return None
        pos = m.end()
        if m.group(2):
            for li in re.findall(r"<li(?:\s[^>]*)?>(.*?)</li>", m.group(3), re.S):
                inner = li.strip()
                one = re.fullmatch(r"<p(?:\s[^>]*)?>(.*?)</p>", inner, re.S)
                out.append((m.group(2), one.group(1) if one and "<p" not in one.group(1) else inner))
        else:
            for k, line in enumerate(re.split(r"<br\s*/?>", m.group(1))):
                out.append(("p" if k == 0 else "pbr", line))
    return out if not s[pos:].strip() else None


def build_blocks(blocks: list[Block] | list[tuple[str, str, str]]) -> str:
    """Inverse of parse_blocks. A third element, if present, is extra attributes (review markup)."""
    out: list[str] = []
    i = 0
    while i < len(blocks):
        kind = blocks[i][0]
        j = i + 1
        if kind in ("ul", "ol"):
            while j < len(blocks) and blocks[j][0] == kind:
                j += 1
            lis = []
            for b in blocks[i:j]:
                attrs = b[2] if len(b) > 2 else ""
                inner = b[1] if attrs or b[1].lstrip().startswith("<p") else f"<p>{b[1]}</p>"
                lis.append(f"<li{attrs}>{inner}</li>")
            out.append(f"<{kind}>{''.join(lis)}</{kind}>")
        else:  # a paragraph and the <br> lines that continue it
            while j < len(blocks) and blocks[j][0] == "pbr":
                j += 1
            lines = [f"<span{b[2]}>{b[1]}</span>" if len(b) > 2 and b[2] else b[1] for b in blocks[i:j]]
            out.append(f"<p>{'<br>'.join(lines)}</p>")
        i = j
    return "".join(out)


def block_text(inner: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", inner or ""))).strip()


def item_by_id(data: dict[str, Any], item_id: str) -> dict[str, Any] | None:
    return next((it for _, sec in sections(data) for it in sec.get("items", []) if it.get("id") == item_id), None)


def item_refs(data: dict[str, Any]) -> dict[str, str]:
    """item id -> ref as used in to_text ("experience.1")."""
    return {it["id"]: f"{key}.{n}" for key, sec in sections(data)
            for n, it in enumerate(sec.get("items", []), 1) if it.get("id")}


@dataclass
class Marks:
    """Review overlay for the posting workspace: diff markup, and click targets for comments."""
    fields: dict[tuple[str, str], str] = field(default_factory=dict)  # (item id | "basics", field) -> html
    desc: dict[str, str] = field(default_factory=dict)  # item id | "summary" -> html
    items: dict[str, tuple[str, str]] = field(default_factory=dict)  # item id -> (css class, change id)
    sections: dict[str, tuple[str, str]] = field(default_factory=dict)  # section key -> (css class, change id)
    banners: list[str] = field(default_factory=list)  # html shown above the resume (e.g. a new section order)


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


def _q(text: str) -> str:
    """A click target in the review view: the line's text, quoted back in comments."""
    return f' data-quote="{html.escape(text)}"'


def _item(kind: str, it: dict[str, Any], level_style: str, marks: Marks | None = None, ref: str = "") -> str:
    iid = it.get("id", "")
    get = lambda f: str(it.get(f) or "").strip()  # noqa: E731

    def pick(fields: tuple[str, ...]) -> tuple[str, str]:  # first non-empty field -> (field, value)
        return next(((f, get(f)) for f in fields if get(f)), (fields[0], ""))

    when = pick(("period", "date"))
    if kind == "experience":
        name, right, sub, sub_right = ("company", get("company")), when, ("position", get("position")), \
            ("location", get("location"))
    elif kind == "education":
        name, right, sub, sub_right = ("school", get("school")), ("degree", get("degree")), ("area", get("area")), when
    else:
        name = pick(TITLE_FIELDS)
        sub = next(((f, get(f)) for f in SUBTITLE_FIELDS if get(f) and f != name[0] and get(f) != name[1]), ("", ""))
        right, sub_right = when, ("", "")
    bold = bool(name[1])
    if not name[1] and sub[1]:  # e.g. a second role at the same employer: the role leads, unbolded
        name, sub = sub, ("", "")
        if not right[1]:
            right, sub_right = sub_right, ("", "")
    url = it.get("website") or it.get("url") or {}
    url = url.get("url", "") if isinstance(url, dict) else str(url)

    def h(fv: tuple[str, str]) -> str:  # a field's html: diff markup in review, else the plain value
        return marks.fields.get((iid, fv[0])) or _e(fv[1]) if marks else _e(fv[1])

    def row(left: str, rgt: str, cls: str = "row") -> str:
        return f'<div class="{cls}"><span>{left}</span><span class="right">{rgt}</span></div>'

    icon = _icon(it.get("icon")) if kind == "skills" else ""
    marked_name = bool(marks and (iid, name[0]) in marks.fields)
    head = []
    if name[1] or right[1]:
        left = _link(url, name[1]) if url and not marked_name else h(name)
        if not url and not marked_name and (m := re.fullmatch(r"(.+?)\s+(\([^()]*\s[^()]*\))", name[1])):
            left = f'{_e(m[1])} <span class="note">{_e(m[2])}</span>'  # "Name (a note)" unbolds the note; "(MIT)" stays
        head.append(row(icon + left, h(right), "row title" if bold else "row"))
    if sub[1] or sub_right[1]:
        head.append(row(h(sub), h(sub_right)))
    if kind == "education" and get("grade"):
        head.append(row(h(("grade", get("grade"))), h(("location", get("location")))))
    if get("proficiency"):
        head.append(row(h(("proficiency", get("proficiency"))), ""))
    body = ""
    if it.get("keywords"):
        kw = marks.fields.get((iid, "keywords")) if marks else None
        body += f'<div class="keywords">{kw or _e(", ".join(it["keywords"]))}</div>'
    if it.get("level"):
        dots = "".join(f'<span class="dot{" on" if i < int(it["level"]) else ""}"></span>' for i in range(5))
        body += f'<div class="level {level_style}">{dots}</div>'
    desc = marks.desc.get(iid) if marks else None
    if desc or it.get("description"):
        body += f'<div class="desc">{desc or sanitize(it["description"])}</div>'
    if not marks:
        return f'<div class="item">{"".join(head)}{body}</div>'
    cls, change = marks.items.get(iid, ("", ""))
    extra = f' data-change="{change}"' if change else ""
    return (f'<div class="item {cls}" data-ref="{ref}"{_q(item_title(it) or ref)}{extra}>'
            f'{"".join(head)}{body}</div>')


def render_html(data: dict[str, Any], page: str = "a4", photo: Path | None = None,
                marks: Marks | None = None) -> str:
    """The resume as one HTML page. With `marks`, the review view: diff markup, click targets for
    comments and a small script that reports clicks to the workspace page around the iframe."""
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
    bm = (lambda f: marks.fields.get(("basics", f))) if marks else (lambda f: None)  # noqa: E731
    headline = (f'<div class="headline">{bm("headline") or _e(b["headline"])}</div>'
                if b.get("headline") or bm("headline") else "")
    links = "".join(f"<span>{c}</span>" for c in contacts)
    review = f' data-ref="basics"{_q(b.get("name") or "")}' if marks else ""
    header = (f'<header{review}>{img}<div><h1>{bm("name") or _e(b.get("name"))}</h1>{headline}'
              f'<div class="contacts">{links}</div></div></header>')

    parts = [f'<div class="banner">{x}</div>' for x in (marks.banners if marks else [])] + [header]
    summary = data.get("summary") or {}
    order = section_order(data)
    named = dict(sections(data))
    for key in order:
        sec_cls, sec_change = marks.sections.get(key, ("", "")) if marks else ("", "")
        sec_attrs = f' class="{sec_cls}" data-change="{sec_change}"' if sec_change else ""
        if key == "summary":
            content = (marks.desc.get("summary") if marks else None) or sanitize(summary.get("content", ""))
            if html_to_lines(content) and (not summary.get("hidden") or sec_change):
                ref = ' data-ref="summary"' if marks else ""
                parts.append(f'<section{sec_attrs}{ref}><h2>{_e(summary.get("title") or "Summary")}</h2>'
                             f'<div class="desc">{content}</div></section>')
            continue
        sec = named.get(key)
        if not sec or (sec.get("hidden") and not sec_change):
            continue
        items = [it for it in sec.get("items", []) if not it.get("hidden") or (marks and it.get("id") in marks.items)]
        if not items:
            continue
        kind = sec.get("type", key) if key not in data.get("sections", {}) else key
        level_style = design.get("level", {}).get("type", "circle")
        cols = max(1, int(sec.get("columns") or 1))
        refs = item_refs(data) if marks else {}
        parts.append(f'<section{sec_attrs}><h2>{_e(section_title(key, sec))}</h2>'
                     f'<div class="items" style="grid-template-columns:repeat({cols},1fr)">'
                     + "".join(_item(kind, it, level_style, marks, refs.get(it.get("id", ""), "")) for it in items)
                     + "</div></section>")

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
.item{{break-inside:auto}}  /* a long entry may continue on the next page instead of leaving a gap */
.row{{break-inside:avoid;break-after:avoid}} .desc li,.desc p{{break-inside:avoid;orphans:2;widows:2}}
.row{{display:flex;justify-content:space-between;gap:12pt}}
.row .right{{text-align:right;white-space:nowrap}}
.row.title>span:first-child{{font-weight:500}} .row.title .note{{font-weight:400}}
.desc p{{margin:0}} .desc ul,.desc ol{{margin:{gap_y / 2}pt 0;padding-left:13pt}}
.desc li{{margin:0 0 {gap_y / 3}pt;padding-left:2pt}} .desc li p{{margin:0}}
.desc>p+p{{margin-top:{gap_y / 2}pt}} .row+.desc,.keywords+.desc{{margin-top:{gap_y / 3}pt}}
.keywords{{opacity:.8}}
.level{{display:flex;gap:4pt;margin-top:4pt}}
.dot{{flex:none;width:7pt;height:7pt;border-radius:50%;border:1px solid var(--primary)}}
.level.square .dot,.level.rectangle .dot{{border-radius:1pt}}
.dot.on{{background:var(--primary)}}
{custom_css.get('value', '') if custom_css.get('enabled') else ''}
{REVIEW_CSS if marks else ''}
"""
    title = f"{b.get('name') or 'Resume'}"
    return (f'<!doctype html><html lang="{_e(pg.get("locale", "en"))}"><head><meta charset="utf-8">'
            f"<title>{_e(title)}</title><style>{css}</style></head><body><main>{''.join(parts)}</main>"
            f"{REVIEW_SCRIPT if marks else ''}</body></html>")


REVIEW_CSS = """
ins.a{background:#dcfce7;color:#14532d;text-decoration:none;border-radius:2px}
del.d{background:#fee2e2;color:#7f1d1d;border-radius:2px}
.blk-add{background:#dcfce7;color:#14532d} .blk-del{background:#fee2e2;color:#7f1d1d;text-decoration:line-through}
.item.will-hide{opacity:.5;text-decoration:line-through;background:#fee2e2}
.item.will-show,.item.will-add,section.will-show{background:#dcfce7}
section.will-hide{opacity:.5;text-decoration:line-through}
[data-quote]{cursor:pointer;border-radius:2px}
[data-quote]:hover{outline:1px dashed #94a3b8;outline-offset:1px}
[data-change]{cursor:pointer}
.commented{box-shadow:inset 3px 0 0 #eab308;background-color:#fef9c3}
.picked{outline:2px solid #3b82f6 !important;outline-offset:1px}
::highlight(jf-pick){background-color:#bfdbfe}
.banner{font:9pt system-ui,sans-serif;background:#f1f5f9;border-radius:4px;padding:4pt 6pt;margin-bottom:6pt}
"""

# Clicks go to the page around the iframe, which shows accept / reject / comment there. Highlighted
# text stays marked (a CSS highlight outlives the selection moving to the comment box) until the
# page around sends jf-unpick.
REVIEW_SCRIPT = r"""<script>
const mark = r => { if (window.CSS && CSS.highlights) r ? CSS.highlights.set('jf-pick', new Highlight(r)) : CSS.highlights.delete('jf-pick') }
const unpick = () => { mark(null); document.querySelectorAll('.picked').forEach(x => x.classList.remove('picked')) }
addEventListener('message', e => { if (e.origin === location.origin && e.data && e.data.type === 'jf-unpick') unpick() })
document.addEventListener('click', e => {
  if (e.target.closest('a')) e.preventDefault()
  unpick()
  // Highlighted text: a comment on exactly that, on the item it sits in.
  const sel = getSelection(), text = sel && !sel.isCollapsed ? sel.toString().replace(/\s+/g, ' ').trim() : ''
  if (text) {
    const range = sel.getRangeAt(0), n = range.commonAncestorContainer, r = range.getBoundingClientRect()
    mark(range.cloneRange())
    const it = (n.nodeType === 1 ? n : n.parentElement).closest('[data-ref]')
    parent.postMessage({ type: 'jf-pick', ref: it ? it.dataset.ref : '', quote: text, change: null,
      x: r.left, y: r.bottom, w: r.width }, location.origin)
    return
  }
  const t = e.target.closest('[data-quote]')
  if (!t) { parent.postMessage({ type: 'jf-pick', ref: null }, location.origin); return }
  t.classList.add('picked')
  const ch = e.target.closest('[data-change]'), it = t.closest('[data-ref]'), r = t.getBoundingClientRect()
  parent.postMessage({ type: 'jf-pick', ref: it ? it.dataset.ref : '', quote: t.dataset.quote,
    change: ch ? ch.dataset.change : null, x: r.left, y: r.bottom, w: r.width }, location.origin)
})
</script>"""


def _chrome() -> Path:
    """Where Playwright's `channel="chrome"` looks for Google Chrome on this OS."""
    if sys.platform == "darwin":
        return Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if sys.platform == "win32":
        tails = [os.environ.get(v) for v in ("LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)")]
        found = [Path(t) / "Google/Chrome/Application/chrome.exe" for t in tails if t]
        return next((p for p in found if p.exists()), found[0] if found else Path("chrome.exe"))
    return Path("/opt/google/chrome/chrome")


CHROME = _chrome()


class NoChrome(RuntimeError):
    """No browser to print with; the message is shown to the user."""


def render_pdf(html_text: str, page: str = "a4") -> bytes:
    """Print with the installed Google Chrome (via Playwright, no browser download); without it,
    Playwright's own Chromium (`playwright install chromium`, e.g. Linux on ARM has no Chrome)."""
    from playwright.sync_api import Error, sync_playwright

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="chrome" if CHROME.exists() else None, headless=True)
        except Error as e:
            log.warning("Chrome did not start: %s", e)
            raise NoChrome("Google Chrome didn't start on the computer running kiasume. Install it there, or run: "
                           "uv run playwright install chromium") from e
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


def pdf_name(data: dict[str, Any], company: str | None = None, kind: str = "Resume") -> str:
    """ASCII only: it goes into a Content-Disposition header."""
    clean = lambda v: re.sub(r"\s+", " ", re.sub(r"[^A-Za-z0-9 .&-]+", "", v or "")).strip()  # noqa: E731
    name = clean(data.get("basics", {}).get("name")) or "Resume"
    tail = f" - {clean(company)}" if clean(company) else ""
    return f"{name} {kind}{tail}.pdf"


def join_pdfs(pdfs: list[bytes]) -> bytes:
    """One PDF of the given ones' pages, in order (a cover letter, then the resume)."""
    import pymupdf
    with pymupdf.open() as out:
        for pdf in pdfs:
            with pymupdf.open(stream=pdf, filetype="pdf") as doc:
                out.insert_pdf(doc)
        return out.tobytes()


# -- cover letters ------------------------------------------------------------------------------

def _letter_blocks(md: str) -> list[tuple[str, list[str]]]:
    """A letter's paragraphs as ("p", lines) and its bullets as ("li", [line]), in order. What the
    letters use: paragraphs, "- " bullet blocks and **bold** (a "# " heading line is dropped)."""
    out: list[tuple[str, list[str]]] = []
    for block in re.split(r"\n\s*\n", md.strip()):
        lines = [ln.rstrip() for ln in block.split("\n") if not ln.startswith("# ")]
        if not lines:
            continue
        if all(ln.startswith(("- ", "* ")) for ln in lines):
            out += [("li", [ln[2:]]) for ln in lines]
        else:
            out.append(("p", lines))
    return out


def _letter_page(body: str, review: bool = False) -> str:
    """The A4 page around a letter: printed (render_pdf), or the review view at A4 width."""
    faces = "".join(
        f"@font-face{{font-family:Plex;font-weight:{w};src:url(data:font/woff2;base64,"
        f"{base64.b64encode((ASSETS / 'fonts' / f'ibm-plex-serif-latin-{w}-normal.woff2').read_bytes()).decode()})}}"
        for w in (400, 600))
    screen = "body{margin:0;padding:22mm} span.commented{box-shadow:none}" + REVIEW_CSS if review else ""
    return (f"<!doctype html><html><head><meta charset=utf-8><style>{faces}"
            "@page{size:A4;margin:22mm} body{font-family:Plex,serif;font-size:10.5pt;line-height:1.5;color:#111}"
            "p{margin:0 0 9pt} ul{margin:0 0 9pt;padding-left:16pt} li{margin-bottom:4pt} b{font-weight:600}"
            "a{color:inherit;text-decoration:underline;text-decoration-thickness:.5pt}"
            f"{screen}</style></head><body>{body}{REVIEW_SCRIPT if review else ''}</body></html>")


def _join_blocks(blocks: list[tuple[str, str]]) -> str:
    """("p" | "li", html) blocks as HTML, consecutive bullets in one list."""
    out, i = [], 0
    while i < len(blocks):
        j = i + 1
        if blocks[i][0] == "li":
            while j < len(blocks) and blocks[j][0] == "li":
                j += 1
            out.append("<ul>" + "".join(b for _, b in blocks[i:j]) + "</ul>")
        else:
            out.append(blocks[i][1])
        i = j
    return "".join(out)


_MD_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^\s)\"]+)\)")


def letter_html(md: str) -> str:
    """A cover letter's markdown as an A4 page in the resume's font, for render_pdf. [text](url)
    links stay clickable in the PDF."""
    bold = lambda t: _MD_LINK.sub(r'<a href="\2">\1</a>',  # noqa: E731
                                  re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(t, quote=False)))
    return _letter_page(_join_blocks([(k, f"<li>{bold(ls[0])}</li>" if k == "li"
                                       else "<p>" + "<br>".join(bold(ln) for ln in ls) + "</p>")
                                      for k, ls in _letter_blocks(md)]))


_TOKEN = re.compile(r"\n|[^\S\n]+|\S+")


def doc_review_html(md: str, proposed: str | None = None, quotes: list[str] | tuple[str, ...] = (),
                    ref: str = "cover-letter") -> str:
    """A letter-like document (the cover letter, the answers) as the review view, like the resume's:
    a proposed version as word-level changes over the current one (red = removed, green = added),
    the text comments quote highlighted, and the same click and highlight script. Every paragraph
    is a comment target with the given ref."""
    cur = _letter_blocks(md)
    new = _letter_blocks(proposed) if proposed is not None else cur
    plain = lambda ls: "\n".join(ln.replace("**", "") for ln in ls)  # noqa: E731
    is_bold = lambda ls: all(ln.startswith("**") and ln.endswith("**") for ln in ls)  # noqa: E731
    shown: list[tuple[str, bool, str, list[tuple[str, str]]]] = []  # kind, bold, class, [(token, ""|a|d)]

    def whole(kind: str, ls: list[str], cls: str, t: str) -> None:
        shown.append((kind, is_bold(ls), cls, [(x, t) for x in _TOKEN.findall(plain(ls))]))

    sm = SequenceMatcher(None, [(k, plain(ls)) for k, ls in cur], [(k, plain(ls)) for k, ls in new], autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            for k, ls in new[j1:j2]:
                whole(k, ls, "", "")
            continue
        pairs = min(i2 - i1, j2 - j1) if op == "replace" else 0  # reworded paragraphs: diff their words
        for (_, old), (k, ls) in zip(cur[i1:i1 + pairs], new[j1:j1 + pairs]):
            a, b = _TOKEN.findall(plain(old)), _TOKEN.findall(plain(ls))
            toks: list[tuple[str, str]] = []
            for wop, a1, a2, b1, b2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
                toks += ([(x, "") for x in b[b1:b2]] if wop == "equal"
                         else [(x, "d") for x in a[a1:a2]] + [(x, "a") for x in b[b1:b2]])
            shown.append((k, is_bold(ls), "", toks))
        for k, ls in cur[i1 + pairs:i2]:
            whole(k, ls, "blk-del", "d")
        for k, ls in new[j1 + pairs:j2]:
            whole(k, ls, "blk-add", "a")

    found: set[int] = set()  # each quote highlights its first match, in the new wording or else the old
    out: list[tuple[str, str]] = []
    for kind, bold, cls, toks in shown:
        hits = [False] * len(toks)
        for qi, q in enumerate(quotes):
            words = [re.escape(w) for w in q.split()]
            for side in ("d", "a"):  # leave out the removed words, then the added ones
                if qi in found or not words:
                    break
                idx = [i for i, (_, ch) in enumerate(toks) if ch != side]
                starts, text = [], ""
                for i in idx:
                    starts.append(len(text))
                    text += toks[i][0]
                m = re.search(r"\s+".join(words), text)
                if m:
                    found.add(qi)
                    for i, st in zip(idx, starts):
                        if st < m.end() and st + len(toks[i][0]) > m.start():
                            hits[i] = True
        runs: list[list[Any]] = []  # [text, change kind, highlighted]
        for (t, ch), hit in zip(toks, hits):
            if runs and runs[-1][1:] == [ch, hit]:
                runs[-1][0] += t
            else:
                runs.append([t, ch, hit])
        inner = ""
        for t, ch, hit in runs:
            h = html.escape(t).replace("\n", "<br>")
            h = f'<span class="commented">{h}</span>' if hit else h
            inner += f'<ins class="a">{h}</ins>' if ch == "a" else f'<del class="d">{h}</del>' if ch == "d" else h
        if bold:
            inner = f"<b>{inner}</b>"
        quote = " ".join("".join(t for t, ch in toks if ch != "d" or cls == "blk-del").split())
        attrs = (f' class="{cls}"' if cls else "") + f' data-quote="{html.escape(quote)}"'
        out.append((kind, f"<li{attrs}>{inner}</li>" if kind == "li" else f"<p{attrs}>{inner}</p>"))
    return _letter_page(f'<div data-ref="{html.escape(ref)}">{_join_blocks(out)}</div>', review=True)
