"""Markdown to styled terminal rows, one line at a time (answers stream in)."""

from __future__ import annotations

import re
from typing import List, Optional

from . import theme as themes
from .term import truncate, width, wrap

INLINE = re.compile(
    r"(?P<code>`+)(?P<code_text>.+?)(?P=code)"
    r"|\*\*(?P<bold>[^*]+?)\*\*"
    r"|__(?P<bold2>[^_]+?)__"
    r"|~~(?P<strike>.+?)~~"
    r"|(?<![\w*])\*(?P<em>[^*\s](?:[^*]*[^*\s])?)\*(?![\w*])"
    r"|(?<![\w])_(?P<em2>[^_\s](?:[^_]*[^_\s])?)_(?![\w])"
    r"|\[(?P<link>[^\]]+)\]\((?P<url>[^)\s]+)\)"
)

KEYWORDS = set("""
and as assert async await break case catch class const continue def default del do elif else enum
except export extends false final finally fn for from func function go if impl import in interface
is lambda let loop match mod mut new nil none not null or package pass pub raise return self static
struct super switch this throw true try type typeof use var void while with yield None True False
""".split())
TOKEN = re.compile(
    r"(?P<comment>#(?![!\[]).*$|//.*$|--\s.*$)"
    r"|(?P<string>\"(?:\\.|[^\"\\])*\"?|'(?:\\.|[^'\\])*'?|`[^`]*`?)"
    r"|(?P<number>\b\d+(?:\.\d+)?\b)"
    r"|(?P<word>\b[A-Za-z_][A-Za-z0-9_]*\b)"
)
NO_HASH_COMMENT = {"js", "javascript", "ts", "typescript", "tsx", "jsx", "c", "cpp", "c++", "java", "go",
                   "rust", "rs", "cs", "csharp", "kotlin", "swift", "css", "scss", "json", "php"}


def inline(text: str, base: str = "") -> str:
    """`code`, **bold**, *italic*, ~~strike~~ and [links](url)."""
    t = themes.current
    if not t.on:
        return INLINE.sub(lambda m: m.group("code_text") or m.group("bold") or m.group("bold2")
                          or m.group("strike") or m.group("em") or m.group("em2")
                          or (f"{m.group('link')} ({m.group('url')})" if m.group("link") else m.group(0)), text)
    reopen = base

    def sub(m: "re.Match[str]") -> str:
        if m.group("code_text") is not None:
            out = t.style(m.group("code_text"), "code")
        elif m.group("bold") or m.group("bold2"):
            out = t.style(m.group("bold") or m.group("bold2"), bold=True)
        elif m.group("strike"):
            out = t.style(m.group("strike"), strike=True)
        elif m.group("em") or m.group("em2"):
            out = t.style(m.group("em") or m.group("em2"), italic=True)
        elif m.group("link"):
            out = t.style(m.group("link"), "accent2", under=True) + t.style(f" ({m.group('url')})", "dim")
        else:
            return m.group(0)
        return out + reopen

    return INLINE.sub(sub, text)


def highlight(line: str, lang: str = "") -> str:
    """Light syntax colouring for one line of code."""
    t = themes.current
    if not t.on:
        return line
    lang = lang.lower()
    out: List[str] = []
    pos = 0
    for m in TOKEN.finditer(line):
        kind = m.lastgroup
        text = m.group(0)
        if kind == "comment" and text.startswith("#") and lang in NO_HASH_COMMENT:
            kind = None
        if kind == "comment" and text.startswith("--") and lang not in ("sql", "lua", "haskell", "hs"):
            kind = None
        out.append(line[pos:m.start()])
        if kind == "comment":
            out.append(t.style(text, "comment", italic=True))
        elif kind == "string":
            out.append(t.style(text, "string"))
        elif kind == "number":
            out.append(t.style(text, "number"))
        elif kind == "word" and text in KEYWORDS:
            out.append(t.style(text, "keyword"))
        else:
            out.append(text)
        pos = m.end()
        if kind == "comment":
            break
    out.append(line[pos:])
    return "".join(out)


class Markdown:
    """Stateful: remembers whether it is inside a ``` code block."""

    def __init__(self) -> None:
        self.code_lang: Optional[str] = None   # None: not in a code block

    def reset(self) -> None:
        self.code_lang = None

    def line(self, raw: str, cols: int) -> List[str]:
        """Rows for one source line, each at most `cols` columns."""
        t = themes.current
        stripped = raw.strip()
        fence = re.match(r"^\s*(```+|~~~+)\s*([\w+#.-]*)", raw)
        if fence:
            if self.code_lang is None:
                self.code_lang = fence.group(2) or ""
                label = self.code_lang or "code"
                return [t.style("╭─ " + label, "faint")]
            self.code_lang = None
            return [t.style("╰─", "faint")]
        if self.code_lang is not None:
            gutter = t.style("│ ", "faint")
            text = raw.replace("\t", "    ")
            body = highlight(text, self.code_lang)
            if width(text) + 2 <= cols:
                return [gutter + body]
            return wrap(body, cols, gutter, gutter)
        if not stripped:
            return [""]
        heading = re.match(r"^(#{1,6})\s+(.*)", stripped)
        if heading:
            level = len(heading.group(1))
            text = heading.group(2).rstrip("#").strip()
            styled = t.style(inline(text, t.sgr("accent2", bold=True)), "accent2", bold=True, under=level == 1)
            return wrap(styled, cols)
        if re.match(r"^(\*\s*\*\s*\*|-\s*-\s*-|_\s*_\s*_)[\s*_-]*$", stripped):
            return [t.style("─" * min(cols, 60), "faint")]
        quote = re.match(r"^>\s?(.*)", stripped)
        if quote:
            bar = t.style("▎ ", "accent")
            return wrap(t.style(inline(quote.group(1), t.sgr(italic=True)), italic=True), cols, bar, bar)
        bullet = re.match(r"^(\s*)([-*+])\s+(\[[ xX]\]\s+)?(.*)", raw)
        if bullet:
            indent = " " * min(len(bullet.group(1).replace("\t", "  ")), 12)
            box = bullet.group(3)
            if box:
                mark = t.style("☒ ", "ok") if box.strip().lower() == "[x]" else "☐ "
            else:
                mark = t.style("• ", "accent")
            rest = indent + " " * width(mark)
            return wrap(inline(bullet.group(4)), cols, indent + mark, rest)
        numbered = re.match(r"^(\s*)(\d+[.)])\s+(.*)", raw)
        if numbered:
            indent = " " * min(len(numbered.group(1)), 12)
            mark = t.style(numbered.group(2), "accent") + " "
            return wrap(inline(numbered.group(3)), cols, indent + mark, indent + " " * width(mark))
        if stripped.startswith("|") and stripped.endswith("|"):
            if re.match(r"^\|[\s:|-]+\|$", stripped):
                return [t.style(truncate(stripped.replace("-", "─"), cols), "faint")]
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            sep = t.style(" │ ", "faint")
            return [truncate(t.style("│ ", "faint") + sep.join(inline(c) for c in cells) + t.style(" │", "faint"),
                             cols)]
        return wrap(inline(raw.rstrip()), cols)

    def render(self, text: str, cols: int) -> List[str]:
        rows: List[str] = []
        for raw in text.split("\n"):
            rows.extend(self.line(raw, cols))
        return rows
