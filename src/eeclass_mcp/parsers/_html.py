"""Shared HTML-to-Markdown helper for rich-text fields on ee-class pages."""

import copy
import re
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from bs4 import Tag
from markdownify import MarkdownConverter

# Session-bound access credentials; never let them reach model output (compare lowercased).
CREDENTIAL_PARAMS = frozenset({"ajaxauth", "auth", "anticsrf"})

_BLANK_LINES = re.compile(r"\n{3,}")


def _clean_url(value: str, base_url: str) -> str:
    """Absolute URL with the session-bound `CREDENTIAL_PARAMS` removed from the query."""
    parts = urlsplit(urljoin(base_url, value))
    params = parse_qsl(parts.query, True)
    query = urlencode([(k, v) for k, v in params if k.lower() not in CREDENTIAL_PARAMS])
    return urlunsplit(parts._replace(query=query))


def html_to_markdown(el: Tag, base_url: str) -> str | None:
    """Convert `el`'s contents to Markdown; `None` when nothing but whitespace remains.

    Works on a copy. Relative `a[href]` / `img[src]` become absolute against `base_url`,
    `CREDENTIAL_PARAMS` are dropped from the query (other parameters stay), and `javascript:`
    links keep only their text.
    """
    root = copy.copy(el)
    root.name = "div"  # only the contents matter; a `dd` wrapper would add a `:` prefix
    for link in root.select("a[href]"):
        href = str(link.get("href")).strip()
        if href.lower().startswith("javascript:"):
            link.unwrap()
        else:
            link["href"] = _clean_url(href, base_url)
    for img in root.select("img[src]"):
        img["src"] = _clean_url(str(img.get("src")).strip(), base_url)
    text = MarkdownConverter(heading_style="ATX").convert_soup(root)
    text = _BLANK_LINES.sub("\n\n", text.replace("\xa0", " ")).strip()
    return text or None
