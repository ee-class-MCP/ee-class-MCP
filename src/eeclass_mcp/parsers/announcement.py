"""HTML parsers for NCU ee-class course announcements.

Two pages are involved:

* ``/course/bulletin/{course_id}`` -- the announcement list (id, title, author, date, url).
* ``/bulletin/content/?id=...`` -- a single announcement (body, attachments). This page has no
  title element, so the caller passes the title taken from the list.

``Announcement.url`` is always the course announcement list (``/course/bulletin/{course_id}``).
The per-announcement ``data-url`` carries an ``ajaxAuth`` token that acts as an access credential
(requests without it get 403), so it must never end up in model output. Fetching one
announcement's content therefore needs the ``data-url`` from the list HTML, which the model
cannot carry.
"""

import copy
import logging
import re
from datetime import datetime
from urllib.parse import parse_qs, parse_qsl, urljoin, urlparse

from bs4 import BeautifulSoup, Tag

from eeclass_mcp.models.announcement import Announcement
from eeclass_mcp.models.attachment import Attachment

from ._html import CREDENTIAL_PARAMS, html_to_markdown
from ._time import TAIPEI, parse_ee_datetime
from .assignment import DEFAULT_BASE_URL

logger = logging.getLogger(__name__)

_BLANK_DATES = {"", "-"}
# The author is the trailing ", by NAME"; course names may contain "by" too.
_META_AUTHOR = re.compile(r"(?:^|,)\s*by\s+([^,]+?)\s*$")
_FILEDOWNLOAD_HREF = re.compile(r"^/filedownload/(\d+)")
_META_DATE = re.compile(
    r"公告日期:?\s*(\d{4}-\d{1,2}-\d{1,2}(?:\s+\d{1,2}:\d{2})?|\d{1,2}-\d{1,2}(?:\s+\d{1,2}:\d{2})?)"
)


_DATE_ONLY = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_MONTH_DAY = re.compile(r"^\d{1,2}-\d{1,2}$")


def _reference_now(now: datetime | None) -> datetime:
    """``now`` in Taipei time; a naive ``now`` is Taipei time, not the machine's local time."""
    current = now or datetime.now(TAIPEI)
    if current.tzinfo is None:
        current = current.replace(tzinfo=TAIPEI)
    return current.astimezone(TAIPEI)


def _lenient_datetime(text: str, now: datetime | None) -> datetime | None:
    """Parse a publish date; blank or ``-`` gives None, unparseable gives None plus a warning.

    Date-only values mean the start of that day (00:00:00), unlike deadlines.
    """
    value = text.strip()
    if value in _BLANK_DATES:
        return None
    reference = _reference_now(now)
    try:
        if m := _DATE_ONLY.match(value):
            year, month, day = (int(g) for g in m.groups())
            return datetime(year, month, day, tzinfo=TAIPEI)
        if _MONTH_DAY.match(value):
            # Shares the closest-year rule; 00:00 because this is a publish date.
            return parse_ee_datetime(f"{value} 00:00", now=reference)
        return parse_ee_datetime(value, now=reference)
    except ValueError:
        logger.warning("Could not parse announcement date %r; leaving published_at empty.", value)
        return None


def _cell_text(row: Tag, css_class: str) -> str:
    cell = row.select_one(f"td.{css_class}")
    return cell.get_text(strip=True) if cell else ""


def _id_from_url(url: str) -> str | None:
    values = parse_qs(urlparse(url).query).get("id")
    return values[0].strip() if values and values[0].strip() else None


def extract_announcement_fetch_urls(html: str) -> dict[str, str]:
    """Return ``{announcement_id: data_url}`` from a course bulletin list page.

    SECURITY: The returned ``data_url`` contains a session-bound ``ajaxAuth`` token
    needed only to fetch ``/bulletin/content/``. Callers must never store, log, or
    expose these URLs in model output or vector database metadata.
    """
    soup = BeautifulSoup(html, "lxml")
    if (
        soup.select_one("table#bulletinMgrTable") is None
        and soup.select_one(".mod_bulletin-list") is None
    ):
        raise ValueError("Not an ee-class announcement list page.")

    urls: dict[str, str] = {}
    for row in soup.select("table#bulletinMgrTable tbody tr"):
        link = row.select_one("a.fs-bulletin-item")
        data_url = str(link.get("data-url", "")).strip() if link else ""
        ann_id = _id_from_url(data_url)
        if ann_id and data_url:
            urls[ann_id] = data_url
    return urls


def parse_announcements(
    html: str,
    course_id: str,
    base_url: str = DEFAULT_BASE_URL,
    now: datetime | None = None,
) -> list[Announcement]:
    """Parse the course announcement list page (``/course/bulletin/{course_id}``).

    Content and attachments are not on the list, so they stay empty here; use
    :func:`parse_announcement_content` for those.

    Raises:
        ValueError: if the page is not an announcement list.
    """
    soup = BeautifulSoup(html, "lxml")
    table = soup.select_one("table#bulletinMgrTable")
    if table is None and soup.select_one(".mod_bulletin-list") is None:
        raise ValueError("Not an ee-class announcement list page.")

    list_url = urljoin(base_url, f"/course/bulletin/{course_id}")
    announcements: list[Announcement] = []
    for row in soup.select("table#bulletinMgrTable tbody tr"):
        link = row.select_one("a.fs-bulletin-item")
        data_url = str(link.get("data-url", "")).strip() if link else ""
        ann_id = _id_from_url(data_url)
        title = link.get_text(strip=True) if link else ""
        if not ann_id or not title:
            continue  # e.g. the "沒有資料" placeholder row
        announcements.append(
            Announcement(
                id=ann_id,
                course_id=course_id,
                title=title,
                author=_cell_text(row, "col-name") or None,
                published_at=_lenient_datetime(_cell_text(row, "col-date"), now),
                url=list_url,
            )
        )
    return announcements


def _has_credential(url: str) -> bool:
    return any(k.lower() in CREDENTIAL_PARAMS for k, _ in parse_qsl(urlparse(url).query))


def _parse_content_attachments(root: Tag, base_url: str, fallback_url: str) -> list[Attachment]:
    """Attachments of a content page; a credentialed link falls back to ``fallback_url``."""
    attachments: list[Attachment] = []
    for link in root.select('.fs-filelist a[href^="/filedownload/"]'):
        name = next(link.stripped_strings, None)
        if not name:
            continue
        href = str(link.get("href"))
        hint = link.select_one(".fs-hint")
        size = hint.get_text(strip=True).strip("()") if hint else None
        m = _FILEDOWNLOAD_HREF.match(href)
        download_url = urljoin(base_url, href)
        attachments.append(
            Attachment(
                id=m.group(1) if m else None,
                filename=name,
                download_url=fallback_url if _has_credential(download_url) else download_url,
                file_size=size or None,
            )
        )
    return attachments


def extract_announcement_attachment_urls(
    html: str, base_url: str = DEFAULT_BASE_URL
) -> dict[str, str]:
    """Return ``{attachment_id: real_download_url}`` from an announcement content page.

    SECURITY: Returned URLs may carry session-bound ``ajaxAuth`` tokens needed solely
    for in-memory downloading. Never store, log, or expose them in model output or RAG metadata.
    """
    soup = BeautifulSoup(html, "lxml")
    urls: dict[str, str] = {}
    for link in soup.select('.fs-filelist a[href^="/filedownload/"]'):
        href = str(link.get("href", "")).strip()
        m = _FILEDOWNLOAD_HREF.match(href)
        if m and href:
            urls[m.group(1)] = urljoin(base_url, href)
    return urls


def parse_announcement_content(
    html: str,
    announcement_id: str,
    course_id: str,
    *,
    title: str,
    base_url: str = DEFAULT_BASE_URL,
    now: datetime | None = None,
) -> Announcement:
    """Parse a single announcement page (``/bulletin/content/?id=...``).

    The page itself carries no title, so the caller passes ``title`` from the list.
    ``content`` is Markdown (absolute URLs, credential parameters removed).

    Raises:
        ValueError: if no title is available or the page is not an announcement.
    """
    soup = BeautifulSoup(html, "lxml")
    body = soup.select_one(".bulletin-content")
    if body is None:
        raise ValueError("Not an ee-class announcement content page.")
    resolved_title = title.strip()
    if not resolved_title:
        raise ValueError("Announcement title must not be empty.")

    content = html_to_markdown(body, base_url)

    author: str | None = None
    published_at: datetime | None = None
    meta = soup.select_one(".app-bulletin-content .modal-iframe-ext2")
    if meta is not None:
        # Skip the course link: its name may contain "by" or a date-like string.
        meta = copy.copy(meta)
        for link in meta.find_all("a"):
            link.decompose()
        meta_text = meta.get_text(strip=True)
        if m := _META_AUTHOR.search(meta_text):
            author = m.group(1) or None
        if m := _META_DATE.search(meta_text):
            published_at = _lenient_datetime(m.group(1), now)

    url = urljoin(base_url, f"/course/bulletin/{course_id}")

    return Announcement(
        id=announcement_id,
        course_id=course_id,
        title=resolved_title,
        author=author,
        published_at=published_at,
        url=url,
        content=content,
        attachments=_parse_content_attachments(soup, base_url, url),
    )
