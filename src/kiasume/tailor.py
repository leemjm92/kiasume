"""Proposed resume changes for one posting, reviewed one by one.

Claude proposes a list of changes against the posting's copy of your resume ("working copy",
data/applications/<id>/resume.json); you accept or reject each, or comment and ask for a revision.
A change is small and anchored to what it touches:

    {"ref": "experience.1", "action": "replace", "original": "<the line as it is>", "text": "<new>"}

Actions: replace / insert_after / delete a description line, set_field (position, headline...),
hide / show an item or section, add_item (a new item in a section), order_sections. Refs are resolved to item ids when the change
arrives, so your own edits and reordering don't break them; a change whose line has since gone
reports itself as no longer applying.

The proposal is never stored: it is always the working copy with the pending changes applied, so
editing the working copy by hand keeps every other change intact.
"""

from __future__ import annotations

import copy
import html
import re
import uuid
from difflib import SequenceMatcher
from typing import Any

from .resume import (Marks, block_text, build_blocks, item_by_id, item_refs, item_title, parse_blocks, section_title,
                     sections)

ACTIONS = ("replace", "insert_after", "delete", "set_field", "hide", "show", "add_item", "order_sections")
BASICS_FIELDS = ("name", "headline", "email", "phone", "location")

CHANGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "ref": {"type": "string", "description": "What it changes: an item ref as tagged in the resume "
                                                 "(experience.1), 'summary', 'basics', a section key "
                                                 "(e.g. projects) or 'layout'."},
        "action": {"type": "string", "enum": list(ACTIONS)},
        "field": {"type": "string", "description": "set_field only: position, period, headline, title, "
                                                   "keywords (comma-separated)...; otherwise empty."},
        "original": {"type": "string", "description": "replace / delete: the existing line, copied exactly. "
                                                      "insert_after: the line to insert after (empty = first). "
                                                      "add_item: the ref of the item to place it after "
                                                      "(empty = first in the section). Otherwise empty."},
        "text": {"type": "string", "description": "The new line or field value. order_sections: section keys, "
                                                  "comma-separated, in the new order. add_item: the item's "
                                                  "header line as the resume shows it (\"Name | Position | "
                                                  "Period\"), then one description line per line "
                                                  "(\"- \" for a bullet). Otherwise empty."},
        "risk": {"type": "string", "enum": ["safe", "stretch"],
                 "description": "stretch = would need explaining in an interview."},
        "why": {"type": "string", "description": "One sentence, tied to the posting."},
    },
    "required": ["ref", "action", "field", "original", "text", "risk", "why"],
    "additionalProperties": False,
}


def _norm(text: str) -> str:
    return re.sub(r"^[-•*]\s+", "", block_text(text)).lower()


def resolve(data: dict[str, Any], raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Give each proposed change an id and pin its ref to an item id in `data`."""
    out = []
    for ch in raw:
        ref = ch.get("ref", "").strip().strip("[]")
        target: dict[str, str] | None = None
        if ref in ("summary", "basics", "layout"):
            target = {"kind": ref}
        elif ch.get("action") == "order_sections":
            target = {"kind": "layout"}
        else:
            key, _, n = ref.rpartition(".")
            named = dict(sections(data))
            if n.isdigit() and key in named and 1 <= int(n) <= len(named[key].get("items", [])):
                target = {"kind": "item", "id": named[key]["items"][int(n) - 1]["id"]}
            elif ref in named:
                target = {"kind": "section", "id": ref}
        if ch.get("action") == "insert_after" and target and target["kind"] == "section":
            ch = {**ch, "action": "add_item"}  # a line "after" a section is a new item in it
        if ch.get("action") == "add_item":
            target = _add_target(data, ref, ch.get("original", ""))
        out.append({"id": uuid.uuid4().hex[:8], **{k: ch.get(k, "") for k in CHANGE_SCHEMA["properties"]},
                    "ref": ref, "target": target})
    return out


def same_place(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Two proposals for the same thing: one line, field or item, however worded. Any number of lines can go
    after a line, and new items in a section, so those are the same only with the same text."""
    keys = {"replace": ("original",), "delete": ("original",), "insert_after": ("original", "text"),
            "add_item": ("text",), "set_field": ("field",)}.get(a["action"], ())
    where = [(c["target"] or {}).get("kind") and {**c["target"], "after": ""} for c in (a, b)]
    return a["action"] == b["action"] and where[0] == where[1] and all(_norm(a[k]) == _norm(b[k]) for k in keys)


def _add_target(data: dict[str, Any], ref: str, after: str) -> dict[str, str] | None:
    """add_item: the section, and the item it goes after ("" = first), by id."""
    named = dict(sections(data))
    key = ref.rpartition(".")[0] if ref.rpartition(".")[2].isdigit() else ref
    if key not in named:
        return None
    a_key, _, n = after.strip().strip("[]").rpartition(".")
    items = named[key].get("items", [])
    prev = items[int(n) - 1]["id"] if a_key == key and n.isdigit() and 1 <= int(n) <= len(items) else ""
    return {"kind": "section", "id": key, "after": prev}


# Header fields of a new item, per section: the order to_text shows them in (the period comes last).
_ADD_FIELDS = {"experience": ("company", "position", "location"), "education": ("school", "area", "degree")}


def new_item_id(change_id: str) -> str:
    """A new item's id, the same every time the proposal is built, so accepting it keeps it."""
    # The project's old name, kept: the namespace is part of every added item's id.
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"jobs-filter:add_item:{change_id}"))


def new_item(sec: dict[str, Any], key: str, ch: dict[str, Any]) -> dict[str, Any] | None:
    """The item an add_item change adds: shaped like the section's own items."""
    head, *lines = [ln.strip() for ln in ch.get("text", "").strip().splitlines() if ln.strip()] or [""]
    parts = [x.strip() for x in head.split("|") if x.strip()]
    if not parts:
        return None
    item: dict[str, Any] = {}
    if sec.get("items"):  # every field the section's items have, empty, so editors and the export see them
        for f, v in sec["items"][0].items():
            item[f] = "" if isinstance(v, str) else [] if isinstance(v, list) else \
                {k: "" for k in v} if isinstance(v, dict) and all(isinstance(x, str) for x in v.values()) else \
                copy.deepcopy(v)
    period = parts.pop() if len(parts) > 1 and re.search(r"\d|present", parts[-1], re.I) else ""
    for f, v in zip(_ADD_FIELDS.get(key, ("name", "position")), parts):
        item[f] = v
    if period:
        item["date" if "date" in item and "period" not in item else "period"] = period
    blocks = [("ul" if ln.startswith(("- ", "* ")) else "p", html.escape(ln.lstrip("-* ").strip(), quote=False))
              for ln in lines]
    item.update(id=new_item_id(ch["id"]), hidden=False, description=build_blocks(blocks))
    return item


def _lines_owner(data: dict[str, Any], target: dict[str, str]) -> tuple[dict[str, Any] | None, str]:
    if target["kind"] == "summary":
        return data.setdefault("summary", {}), "content"
    if target["kind"] == "item":
        return item_by_id(data, target["id"]), "description"
    return None, ""


def _find(blocks: list[tuple[str, str]], original: str) -> int | None:
    want = _norm(original)
    return next((i for i, b in enumerate(blocks) if want and _norm(b[1]) == want), None)


def apply(data: dict[str, Any], ch: dict[str, Any]) -> bool:
    """Apply one change in place; False if it no longer fits (its line or item is gone)."""
    t, action, text = ch.get("target"), ch["action"], ch.get("text", "")
    if not t:
        return False
    esc = html.escape(text.strip(), quote=False)
    if action in ("replace", "insert_after", "delete"):
        owner, key = _lines_owner(data, t)
        blocks = parse_blocks(owner.get(key, "")) if owner is not None else None
        if blocks is None:
            return False
        if action == "insert_after" and not ch.get("original", "").strip():
            kind = blocks[0][0] if blocks and blocks[0][0] in ("ul", "ol") else "p"
            blocks.insert(0, (kind, esc))
        else:
            i = _find(blocks, ch.get("original", ""))
            if i is None:
                return False
            kind = blocks[i][0]
            if action == "replace":
                blocks[i] = (kind, esc)
            elif action == "delete":
                del blocks[i]
                if kind == "p" and i < len(blocks) and blocks[i][0] == "pbr":
                    blocks[i] = ("p", blocks[i][1])
            else:
                nxt = blocks[i + 1][0] if i + 1 < len(blocks) else ""
                new = kind if kind in ("ul", "ol") else ("pbr" if nxt == "pbr" else "p")
                blocks.insert(i + 1, (new, esc))
        owner[key] = build_blocks(blocks)
        return True
    if action == "add_item":
        sec = dict(sections(data)).get(t.get("id", "")) if t["kind"] == "section" else None
        if sec is None or (item := new_item(sec, t["id"], ch)) is None:
            return False
        items = sec.setdefault("items", [])
        if any(it.get("id") == item["id"] for it in items):
            return True  # already added (accepted, then applied again)
        after = t.get("after", "")
        at = next((i + 1 for i, it in enumerate(items) if it.get("id") == after), None) if after else 0
        if at is None:
            return False  # the item it was to follow has gone
        items.insert(at, item)
        return True
    if action in ("hide", "show"):
        hidden = action == "hide"
        if t["kind"] == "item":
            it = item_by_id(data, t["id"])
            if it is None:
                return False
            it["hidden"] = hidden
        elif t["kind"] == "section":
            dict(sections(data))[t["id"]]["hidden"] = hidden
        elif t["kind"] == "summary":
            data.setdefault("summary", {})["hidden"] = hidden
        else:
            return False
        return True
    if action == "set_field":
        f = ch.get("field", "").strip()
        if t["kind"] == "basics" and f in BASICS_FIELDS:
            data["basics"][f] = text.strip()
        elif t["kind"] == "summary" and f in ("content", "summary"):
            data.setdefault("summary", {})["content"] = f"<p>{esc}</p>"
        elif t["kind"] == "section" and f == "title":
            dict(sections(data))[t["id"]]["title"] = text.strip()
        elif t["kind"] == "item" and (it := item_by_id(data, t["id"])) is not None:
            if f == "keywords" and isinstance(it.get("keywords"), list):
                it["keywords"] = [k.strip() for k in text.split(",") if k.strip()]
            elif isinstance(it.get(f), str):
                it[f] = text.strip()
            else:
                return False
        else:
            return False
        return True
    if action == "order_sections":
        keys = [k.strip() for k in text.split(",") if k.strip()]
        pages = data.setdefault("metadata", {}).setdefault("layout", {}).setdefault("pages", [])
        if not pages or not keys:
            return False
        known = {k for p in pages for k in (*p.get("main", []), *p.get("sidebar", []))}
        keys = [k for k in keys if k in known or k in dict(sections(data)) or k == "summary"]
        pages[0]["main"] = [*keys, *(k for k in pages[0].get("main", []) if k not in keys)]
        for p in pages[1:]:
            p["main"] = [k for k in p.get("main", []) if k not in keys]
        return True
    return False


def proposed(working: dict[str, Any], changes: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, bool]]:
    """The working copy with every pending change applied, and which ones applied."""
    data = copy.deepcopy(working)
    return data, {ch["id"]: apply(data, ch) for ch in changes}


def accept(working: dict[str, Any], changes: list[dict[str, Any]], change_id: str) -> dict[str, Any]:
    ch = next((c for c in changes if c["id"] == change_id), None)
    if ch is None:
        raise KeyError(change_id)
    data = copy.deepcopy(working)
    if not apply(data, ch):
        raise ValueError("this change no longer applies (its line was edited or removed); reject it instead")
    return data


# -- review view ----------------------------------------------------------------------------------

def word_diff(old: str, new: str, change: str) -> str:
    a, b = re.split(r"(\s+)", old), re.split(r"(\s+)", new)
    sm = SequenceMatcher(None, a, b, autojunk=False)
    esc = lambda xs: html.escape("".join(xs), quote=False)  # noqa: E731
    attr = f' data-change="{change}"' if change else ""
    if sm.ratio() < 0.35:  # mostly rewritten: old then new reads better than confetti
        return (f'<del class="d"{attr}>{esc(a)}</del> ' if old.strip() else "") + f'<ins class="a"{attr}>{esc(b)}</ins>'
    out = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            out.append(esc(b[j1:j2]))
            continue
        if i2 > i1 and "".join(a[i1:i2]).strip():
            out.append(f'<del class="d"{attr}>{esc(a[i1:i2])}</del>')
        if j2 > j1:
            out.append(f'<ins class="a"{attr}>{esc(b[j1:j2])}</ins>')
    return "".join(out)


def _lines_html(old: str, new: str, ref: str, owner: dict[str, str], changes: list[dict[str, Any]],
                commented: set[tuple[str, str]]) -> str | None:
    wb, pb = parse_blocks(old), parse_blocks(new)
    if wb is None or pb is None:
        return None
    mine = [c for c in changes if c.get("target") and c["target"] == owner]

    def who(text: str, old_side: bool) -> str:
        n = _norm(text)
        for c in mine:
            if (old_side and c["action"] in ("replace", "delete") and _norm(c["original"]) == n) or \
                    (not old_side and c["action"] in ("replace", "insert_after") and _norm(c["text"]) == n):
                return c["id"]
        return mine[0]["id"] if mine else ""

    def attrs(text: str, cls: str = "", change: str = "") -> str:
        line = _norm(text)  # a comment on part of the line (highlighted text) marks the line too
        marked = any(r == ref and q and q in line for r, q in commented)
        classes = " ".join(x for x in (cls, "commented" if marked else "") if x)
        return ((f' class="{classes}"' if classes else "") + (f' data-change="{change}"' if change else "")
                + f' data-quote="{html.escape(block_text(text))}"')

    out: list[tuple[str, str, str]] = []
    sm = SequenceMatcher(None, [_norm(b[1]) for b in wb], [_norm(b[1]) for b in pb], autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            out += [(k, inner, attrs(inner)) for k, inner in pb[j1:j2]]
            continue
        olds, news = wb[i1:i2], pb[j1:j2]
        for n in range(max(len(olds), len(news))):
            o, p = (olds[n] if n < len(olds) else None), (news[n] if n < len(news) else None)
            if o and p:
                c = who(p[1], False)
                out.append((p[0], word_diff(block_text(o[1]), block_text(p[1]), c), attrs(p[1], "blk-chg", c)))
            elif p:
                c = who(p[1], False)
                out.append((p[0], html.escape(block_text(p[1]), quote=False), attrs(p[1], "blk-add", c)))
            elif o:
                c = who(o[1], True)
                out.append((o[0], html.escape(block_text(o[1]), quote=False), attrs(o[1], "blk-del", c)))
    return build_blocks(out)


def review_marks(working: dict[str, Any], changes: list[dict[str, Any]],
                 comments: list[dict[str, Any]]) -> tuple[dict[str, Any], Marks]:
    """What the review view renders: the proposal, with every difference from the working copy marked."""
    prop, _ = proposed(working, changes)
    marks = Marks()
    refs = item_refs(prop)
    commented = {(c.get("ref", ""), _norm(c.get("quote", ""))) for c in comments}

    def change_for(kind: str, ident: str, actions: tuple[str, ...], fld: str = "") -> str:
        return next((c["id"] for c in changes if c.get("target") and c["target"].get("kind") == kind
                     and c["target"].get("id", "") == ident and c["action"] in actions
                     and (not fld or c.get("field") == fld)), "")

    old_items = {it["id"]: it for _, sec in sections(working) for it in sec.get("items", []) if it.get("id")}
    for _, sec in sections(prop):
        for it in sec.get("items", []):
            iid, old = it.get("id", ""), old_items.get(it.get("id", ""))
            if old is None:
                c = next((c["id"] for c in changes if c["action"] == "add_item" and new_item_id(c["id"]) == iid), "")
                if c:
                    marks.items[iid] = ("will-add", c)
                continue
            lines = _lines_html(old.get("description", ""), it.get("description", ""), refs.get(iid, ""),
                                {"kind": "item", "id": iid}, changes, commented)
            if lines is not None:
                marks.desc[iid] = lines
            for f, v in it.items():
                was = old.get(f)
                if f == "keywords" and isinstance(v, list) and v != was:
                    marks.fields[(iid, f)] = word_diff(", ".join(was or []), ", ".join(v),
                                                       change_for("item", iid, ("set_field",), f))
                elif isinstance(v, str) and f != "description" and v != (was or ""):
                    marks.fields[(iid, f)] = word_diff(str(was or ""), v, change_for("item", iid, ("set_field",), f))
            if bool(it.get("hidden")) != bool(old.get("hidden")):
                marks.items[iid] = ("will-hide" if it.get("hidden") else "will-show",
                                    change_for("item", iid, ("hide", "show")))

    ws, ps = working.get("summary", {}), prop.get("summary", {})
    lines = _lines_html(ws.get("content", ""), ps.get("content", ""), "summary", {"kind": "summary"}, changes,
                        commented)
    if lines is not None:
        marks.desc["summary"] = lines
    if bool(ws.get("hidden")) != bool(ps.get("hidden")):
        marks.sections["summary"] = ("will-hide" if ps.get("hidden") else "will-show",
                                     change_for("summary", "", ("hide", "show")))
    for f in BASICS_FIELDS:
        if prop["basics"].get(f, "") != working["basics"].get(f, ""):
            marks.fields[("basics", f)] = word_diff(working["basics"].get(f, ""), prop["basics"].get(f, ""),
                                                    change_for("basics", "", ("set_field",), f))
    old_secs = dict(sections(working))
    for key, sec in sections(prop):
        if key in old_secs and bool(sec.get("hidden")) != bool(old_secs[key].get("hidden")):
            marks.sections[key] = ("will-hide" if sec.get("hidden") else "will-show",
                                   change_for("section", key, ("hide", "show")))
    order = lambda d: [k for p in d.get("metadata", {}).get("layout", {}).get("pages", []) for k in p.get("main", [])]  # noqa: E731
    if order(prop) != order(working):
        c = next((c["id"] for c in changes if c["action"] == "order_sections"), "")
        shown = [k for k in order(prop) if k == "summary" or dict(sections(prop)).get(k, {}).get("items")]
        marks.banners.append(f'<span data-change="{c}" data-quote="Section order">New section order: '
                             f'{html.escape(", ".join(shown))}</span>')
    return prop, marks


def label(ch: dict[str, Any], data: dict[str, Any]) -> str:
    """Where a change lands, for the list next to the viewer ("Experience: Northwind")."""
    t = ch.get("target") or {}
    if ch.get("action") == "add_item" and t.get("kind") == "section" and t["id"] in dict(sections(data)):
        head = ch.get("text", "").strip().splitlines()[0] if ch.get("text", "").strip() else ""
        return f"{section_title(t['id'], dict(sections(data))[t['id']])}: new item, {head.split('|')[0].strip()}"
    if t.get("kind") == "item" and (it := item_by_id(data, t["id"])) is not None:
        sec = next((k for k, s in sections(data) if it in s.get("items", [])), "")
        return f"{section_title(sec, dict(sections(data))[sec])}: {item_title(it) or ch['ref']}"
    return {"summary": "Summary", "basics": "Header", "layout": "Section order"}.get(
        t.get("kind", ""), f"Section: {t.get('id', ch.get('ref', '?'))}")
