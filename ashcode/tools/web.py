"""web_fetch: read a web page as text."""

from __future__ import annotations

import html
import re
import urllib.error
import urllib.request
from html.parser import HTMLParser
from typing import Any, Dict, List

from .base import Tool, ToolContext, ToolError, ToolResult, truncate


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head", "template"}
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "pre",
             "section", "article", "header", "footer", "table", "ul", "ol"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")
        if tag in ("h1", "h2", "h3") and not self.skip:
            self.parts.append("#" * int(tag[1]) + " ")
        if tag == "li" and not self.skip:
            self.parts.append("- ")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_to_text(markup: str) -> str:
    parser = _TextExtractor()
    try:
        parser.feed(markup)
        parser.close()
        text = "".join(parser.parts)
    except Exception:
        text = re.sub(r"<[^>]+>", " ", markup)
    text = html.unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return "\n".join(line.strip() for line in text.splitlines()).strip()


class WebFetch(Tool):
    name = "web_fetch"
    kind = "network"
    description = "Fetch a URL (http/https) and return its readable text."
    parameters = {
        "type": "object",
        "properties": {
            "url": {"type": "string"},
            "max_chars": {"type": "integer", "description": "characters to keep (default 20000)"},
        },
        "required": ["url"],
    }

    def run(self, args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
        url = (args.get("url") or "").strip()
        if not re.match(r"^https?://", url):
            raise ToolError("url must start with http:// or https://")
        limit = int(args.get("max_chars") or 20000)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (ashcode)"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read(5_000_000)
                ctype = resp.headers.get("Content-Type", "")
                charset = resp.headers.get_content_charset() or "utf-8"
        except urllib.error.HTTPError as error:
            raise ToolError(f"HTTP {error.code} for {url}")
        except Exception as error:
            raise ToolError(f"cannot fetch {url}: {error}")
        text = raw.decode(charset, "replace")
        if "html" in ctype or text.lstrip().lower().startswith(("<!doctype", "<html")):
            text = html_to_text(text)
        text = truncate(text, min(limit, ctx.output_limit))
        return ToolResult(text or "(empty page)", f"Fetched {len(raw) // 1024} KB from {url}")
