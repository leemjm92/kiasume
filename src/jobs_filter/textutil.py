"""HTML -> plain text, treating posting markup as untrusted.

Hidden-markup and invisible-character handling is ported from
ai-job-search-dev/ai-job-search (MIT, (c) 2026 Mads Lorentzen),
.agents/skills/linkedin-search/cli/src/helpers.ts.
"""

from __future__ import annotations

import html as _html
import re

# Characters a reader never sees but a model does: controls, soft hyphen, bidi
# overrides, zero-width chars, BOM, variation selectors and Unicode tag chars
# (which can spell out a hidden instruction).
_INVISIBLE = re.compile(
    "[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f-\\x9f\\u00ad\\u061c\\u180e\\u200b-\\u200f\\u202a-\\u202e"
    "\\u2060-\\u206f\\ufe00-\\ufe0f\\ufeff\\U000e0000-\\U000e007f\\U000e0100-\\U000e01ef]"
)

_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
_OPEN_TAG = re.compile(r"<([a-zA-Z][a-zA-Z0-9-]*)(\s[^>]*)?>")
_ATTR = re.compile(r"""([^\s"'=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+)))?""")
_HIDING_STYLE = re.compile(
    r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden|mso-hide\s*:\s*all)\b", re.I
)


def strip_invisible(text: str) -> str:
    return _INVISIBLE.sub("", text)


def _is_hidden(attrs: str) -> bool:
    for m in _ATTR.finditer(attrs):
        name = m.group(1).lower()
        value = m.group(2) or m.group(3) or m.group(4) or ""
        if name == "hidden":
            return True
        if name == "style" and _HIDING_STYLE.search(value):
            return True
    return False


def visible_html(src: str) -> str:
    """Drop comments, script/style/template blocks and hidden elements."""
    src = re.sub(r"<!--[\s\S]*?(?:-->|$)", "", src)
    src = re.sub(r"<(script|style|template)\b[^>]*>[\s\S]*?(?:</\1\s*>|$)", "", src, flags=re.I)
    kept: list[str] = []
    start = 0
    pos = 0
    while (m := _OPEN_TAG.search(src, pos)) is not None:
        pos = m.end()
        if not m.group(2) or not _is_hidden(m.group(2)):
            continue
        tag = m.group(1).lower()
        end = m.end()
        if tag not in _VOID_TAGS and not m.group(0).endswith("/>"):
            # Skip to the matching close tag. An unclosed hidden element runs to
            # the end: failing closed drops visible text, failing open leaks.
            end = len(src)
            depth = 1
            for s in re.finditer(rf"<(/?){re.escape(tag)}\b[^>]*>", src[m.end():], flags=re.I):
                if s.group(1):
                    depth -= 1
                elif not s.group(0).endswith("/>"):
                    depth += 1
                if depth == 0:
                    end = m.end() + s.end()
                    break
        kept.append(src[start:m.start()])
        start = end
        pos = end
    kept.append(src[start:])
    return "".join(kept)


def html_to_text(src: str | None) -> str:
    if not src:
        return ""
    text = visible_html(src)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"<\s*br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"<li\b[^>]*>", "\n- ", text, flags=re.I)
    text = re.sub(r"</(p|li|ul|ol|div|h\d|tr|section)>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = _html.unescape(text)
    lines = [" ".join(line.split()) for line in text.split("\n")]
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return strip_invisible(text)


def clean_inline(src: str | None) -> str:
    """Single-line text from an HTML fragment (titles, company names)."""
    return " ".join(html_to_text(src).split())
