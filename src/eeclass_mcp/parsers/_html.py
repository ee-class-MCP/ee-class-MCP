"""Shared HTML-to-Markdown helper for rich-text fields on ee-class pages."""

import copy
import re
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from bs4 import Tag
from markdownify import MarkdownConverter

# Session-bound access credentials; never let them reach model output (compare lowercased).
CREDENTIAL_PARAMS = frozenset({"ajaxauth", "auth", "anticsrf"})

# One or more consecutive credential parameters inside a URL, plus the separator after them.
_CREDENTIAL_PAIR = rf"(?:{'|'.join(sorted(CREDENTIAL_PARAMS))})=[A-Za-z0-9._~%+/=:@!$*-]*"
_CREDENTIALS_IN_TEXT = re.compile(
    rf"([?&;#])(?:{_CREDENTIAL_PAIR}&)*{_CREDENTIAL_PAIR}(&?)", re.IGNORECASE
)
_URL_ATTRS = ("href", "src", "poster")
_TEXT_ATTRS = ("title", "alt")
_BLANK_LINES = re.compile(r"\n{3,}")


def _strip_credentials(text: str) -> str:
    """Remove credential parameters from any URL appearing in `text`."""
    return _CREDENTIALS_IN_TEXT.sub(lambda m: m[1] if m[2] else "", text)


def has_credential(url: str) -> bool:
    """Return True when `url` carries a credential parameter or cannot be parsed safely."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return True
    for k, v in parse_qsl(parts.query, keep_blank_values=True):
        if k.lower() in CREDENTIAL_PARAMS or _CREDENTIALS_IN_TEXT.search(v):
            return True
    return bool(
        (parts.query and _CREDENTIALS_IN_TEXT.search(f"?{parts.query}"))
        or (parts.fragment and _CREDENTIALS_IN_TEXT.search(f"#{parts.fragment}"))
    )


def _clean_url(value: str, base_url: str) -> str | None:
    """Absolute URL without `CREDENTIAL_PARAMS`; `None` when `value` is not a valid URL.

    Credentials are also removed from the fragment and from URLs nested in other parameters.
    """
    try:
        parts = urlsplit(urljoin(base_url, value))
    except ValueError:
        return None
    query = urlencode(
        [
            (k, _strip_credentials(v))
            for k, v in parse_qsl(parts.query, True)
            if k.lower() not in CREDENTIAL_PARAMS
        ]
    )
    fragment = _strip_credentials(f"#{parts.fragment}").removeprefix("#")
    return urlunsplit(parts._replace(query=query, fragment=fragment))


def html_to_markdown(el: Tag, base_url: str) -> str | None:
    """Convert `el`'s contents to Markdown; `None` when nothing but whitespace remains.

    Works on a copy. Relative URLs (links, images, videos) become absolute against `base_url`.
    `CREDENTIAL_PARAMS` are removed from every URL, including URLs written out as text; other
    parameters stay. `javascript:` and malformed links keep only their text.
    """
    root = copy.copy(el)
    root.name = "div"  # only the contents matter; a `dd` wrapper would add a `:` prefix
    for node in root.find_all(string=_CREDENTIALS_IN_TEXT):
        # Keep the node type: a comment must not turn into visible text.
        node.replace_with(type(node)(_strip_credentials(str(node))))
    for tag in root.find_all(True):
        for attr in _TEXT_ATTRS:
            if tag.has_attr(attr):
                tag[attr] = _strip_credentials(str(tag[attr]))
        for attr in _URL_ATTRS:
            if not tag.has_attr(attr):
                continue
            value = str(tag[attr]).strip()
            is_script = value.lower().startswith("javascript:")
            url = None if is_script else _clean_url(value, base_url)
            if url is not None:
                tag[attr] = url
            else:
                del tag[attr]
        if tag.name == "img" and not tag.has_attr("src"):
            tag.replace_with(str(tag.get("alt") or ""))
    text = MarkdownConverter(heading_style="ATX").convert_soup(root)
    text = _BLANK_LINES.sub("\n\n", text.replace("\xa0", " ")).strip()
    return text or None
