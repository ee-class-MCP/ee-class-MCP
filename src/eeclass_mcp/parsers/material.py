"""HTML parsers for NCU ee-class course materials (list ``/course/material/{id}`` and detail
``/media/doc/{id}``).

Credentials: ee-class links often carry ``ajaxAuth``/``auth``/``anticsrf`` parameters. These are
session-bound access tokens and must never reach a model field. A link that carries one is
replaced by a URL the user can open on their own (the material page); see ``_safe_url``.

Known limitation: course activities on the course homepage (``MaterialSource.ACTIVITY``) are not
parsed here.
"""

import logging
import re
from datetime import datetime, timedelta
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Tag

from eeclass_mcp.models.attachment import Attachment
from eeclass_mcp.models.material import MaterialItem, MaterialSource, MaterialType

from ._html import has_credential, html_to_markdown
from ._time import TAIPEI, parse_ee_datetime
from .assignment import DEFAULT_BASE_URL

logger = logging.getLogger(__name__)

_MEDIA_DOC_HREF = re.compile(r"^/media/doc/(\d+)")
_FILEDOWNLOAD_HREF = re.compile(r"/filedownload/(\d+)")
_DATE_ONLY = re.compile(r"^\d{4}-\d{1,2}-\d{1,2}$")
_MONTH_DAY = re.compile(r"^\d{1,2}-\d{1,2}$")
_RELATIVE = re.compile(r"^(\d+)\s*(天|小時|分鐘)前$")
_UPDATED = re.compile(r"更新時間\s*(.+?)\s*(?:,|，|$)")


def _text(el: Tag | None) -> str | None:
    if el is None:
        return None
    # Join text nodes with a space and collapse runs, so "<b>Week 1</b> <i>Intro</i>" keeps
    # its space instead of becoming "Week 1Intro".
    text = " ".join(el.get_text(" ", strip=True).split())
    return text or None


def _safe_url(href: str | None, base_url: str, fallback: str) -> str:
    """Absolute HTTP(S) URL for ``href``, or ``fallback`` when invalid or credentialed."""
    cleaned = (href or "").strip()
    if not cleaned or cleaned.startswith("#") or cleaned.lower().startswith("javascript:"):
        return fallback
    base = (base_url or DEFAULT_BASE_URL).rstrip("/") + "/"
    try:
        url = urljoin(base, cleaned)
        parts = urlsplit(url)
    except ValueError:
        return fallback
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        return fallback
    return fallback if has_credential(url) else url


def _material_page(base_url: str, material_id: str) -> str:
    return f"{(base_url or DEFAULT_BASE_URL).rstrip('/')}/media/doc/{material_id}"


def _lenient_datetime(text: str | None, now: datetime | None) -> datetime | None:
    """Lenient date parser: one odd cell must not break the whole page.

    Date-only values become 00:00:00 (a publish date, not a deadline). ``MM-DD`` takes the year
    closest to ``now``. Relative values ("4 天前") are resolved against ``now``: days drop the
    time of day (00:00), hours/minutes keep it. Anything unparseable becomes None with a warning.
    """
    if text is None:
        return None
    value = text.strip()
    if value in ("", "-"):
        return None
    # A naive ``now`` is Taipei time, not the machine's local time (CI runs in UTC).
    current = now or datetime.now(TAIPEI)
    if current.tzinfo is None:
        current = current.replace(tzinfo=TAIPEI)
    reference = current.astimezone(TAIPEI)
    try:
        if _DATE_ONLY.match(value):
            y, m, d = (int(p) for p in value.split("-"))
            return datetime(y, m, d, tzinfo=TAIPEI)
        if _MONTH_DAY.match(value):
            # Shares the closest-year rule; 00:00 because this is a publish date.
            return parse_ee_datetime(f"{value} 00:00", now=reference)
        if m := _RELATIVE.match(value):
            n, unit = int(m[1]), m[2]
            if unit == "天":
                day = reference - timedelta(days=n)
                return day.replace(hour=0, minute=0, second=0, microsecond=0)
            delta = timedelta(hours=n) if unit == "小時" else timedelta(minutes=n)
            return reference.replace(second=0, microsecond=0) - delta
        return parse_ee_datetime(value, reference)
    except ValueError:
        logger.warning("Unparseable ee-class date %r; leaving it as None.", text)
        return None


def _type_from_icon(row: Tag) -> MaterialType:
    """Infer the material type from the Font Awesome class next to the title.

    Seen in fixtures: ``fa-file-powerpoint`` (slides), ``fa-file-video`` (built-in video, a
    downloadable file), ``fa-file-alt`` (text page). Inferred ("推測", not in any fixture):
    a ``youtube`` icon is a YouTube video; other ``fa-file-*`` icons (pdf, word, ...) are files.
    """
    # Completed items put a checkmark icon before the node label; prefer the label's own type icon.
    icon = row.select_one(".xtree-node-label .icon span.font-icon") or row.select_one(
        "span.fs-iconfont, span.font-icon"
    )
    raw = icon.get("class") if icon else None
    classes = [raw] if isinstance(raw, str) else list(raw or [])
    joined = " ".join(classes)
    if "youtube" in joined:
        return MaterialType.VIDEO
    if "fa-file-powerpoint" in classes:
        return MaterialType.SLIDES
    if not classes or "fa-file-alt" in classes or "fa-file" in classes:
        return MaterialType.PAGE
    return MaterialType.FILE


def parse_materials(
    html: str,
    base_url: str = DEFAULT_BASE_URL,
    now: datetime | None = None,
) -> list[MaterialItem]:
    """Parse the material list of ``/course/material/{course_id}``.

    The list shows no attachments, so ``main_file`` stays None here (use
    :func:`parse_material_detail`).

    Raises:
        ValueError: if the page is not a material list.
    """
    soup = BeautifulSoup(html, "lxml")
    table = soup.select_one("table#materialListTable")
    if table is None:
        raise ValueError("Not an ee-class material list page (no #materialListTable).")

    items: list[MaterialItem] = []
    for row in table.select("tbody tr"):
        link = row.select_one("a[href^='/media/doc/']")
        if link is None:
            continue
        m = _MEDIA_DOC_HREF.match(str(link.get("href")))
        title = _text(link.select_one("span.text")) or _text(link)
        if m is None or title is None:
            continue
        material_id = m.group(1)
        items.append(
            MaterialItem(
                id=material_id,
                title=title,
                type=_type_from_icon(link),
                source=MaterialSource.MATERIAL,
                published_at=_lenient_datetime(_text(row.select_one("td.col-date")), now),
                # Built from the id: the page link itself is the user-openable URL.
                url=_material_page(base_url, material_id),
                duration=_text(row.select_one(".icon .fs-hint")),
            )
        )
    return items


def _parse_attachments(soup: BeautifulSoup, base_url: str, page_url: str) -> list[Attachment]:
    attachments: list[Attachment] = []
    for li in soup.select(".mod_media-attachList ul > li"):
        link = li.select_one("div.text a[href]")
        if link is None:
            continue
        href = str(link.get("href"))
        size_el = link.select_one(".fs-hint")
        size = _text(size_el)
        if size and size.startswith("(") and size.endswith(")"):
            size = size[1:-1].strip() or None
        filename = _text(link.select_one("span.text")) or _text(link)
        if filename and size_el is not None:
            filename = filename.removesuffix(_text(size_el) or "").strip()
        if not filename:
            continue
        m = _FILEDOWNLOAD_HREF.search(href)
        # /filedownload/{id} carries no credential in the fixture; if a credentialed variant ever
        # shows up, fall back to the material page, which the user can open themselves.
        download_url = _safe_url(href, base_url, fallback=page_url)
        attachments.append(
            Attachment(
                id=m.group(1) if m else None,
                filename=filename,
                download_url=download_url,
                file_size=size,
            )
        )
    return attachments


def extract_material_attachment_urls(html: str, base_url: str = DEFAULT_BASE_URL) -> dict[str, str]:
    """Return ``{attachment_id: real_download_url}`` from a material detail page.

    SECURITY: Returned URLs may carry session-bound ``ajaxAuth`` tokens needed solely
    for in-memory downloading. Never store, log, or expose them in model output or RAG metadata.
    """
    soup = BeautifulSoup(html, "lxml")
    base = (base_url or DEFAULT_BASE_URL).rstrip("/") + "/"
    urls: dict[str, str] = {}
    for li in soup.select(".mod_media-attachList ul > li"):
        link = li.select_one("div.text a[href]")
        if link is None:
            continue
        href = str(link.get("href", "")).strip()
        m = _FILEDOWNLOAD_HREF.search(href)
        if m and href:
            urls[m.group(1)] = urljoin(base, href)
    return urls


def extract_material_main_file_info(
    html: str, base_url: str = DEFAULT_BASE_URL
) -> tuple[str, str | None] | None:
    """Return ``(download_url, file_size)`` for a material's main uploaded file.

    On ee-class slide/file pages, the uploaded file is linked via ``/media/download/{id}/?auth=...``
    and its original size appears under ``原始容量`` in ``.mod_media-detail dl``.

    SECURITY: The returned URL carries a session-bound ``auth`` token needed solely for
    in-memory downloading. Never store, log, or expose it in model output or RAG metadata.
    """
    soup = BeautifulSoup(html, "lxml")
    link = soup.select_one('a[href^="/media/download/"]')
    if link is None:
        return None
    href = str(link.get("href", "")).strip()
    if not href:
        return None

    size: str | None = None
    for dt in soup.select(".mod_media-detail dl dt"):
        if _text(dt) == "原始容量":
            dd = dt.find_next_sibling("dd")
            size = _text(dd)
            break

    base = (base_url or DEFAULT_BASE_URL).rstrip("/") + "/"
    return urljoin(base, href), size


def extract_material_slide_image_urls(html: str, base_url: str = DEFAULT_BASE_URL) -> list[str]:
    """Return ordered rendered slide image URLs from ``#pptContainer section.slide img[src]``.

    Used as a native multimodal fallback when a material's main uploaded file is a legacy
    binary format (e.g. ``.ppt``) that cannot be parsed directly with ``python-pptx``.
    """
    soup = BeautifulSoup(html, "lxml")
    base = (base_url or DEFAULT_BASE_URL).rstrip("/") + "/"
    urls: list[str] = []
    for img in soup.select("#pptContainer section.slide img[src]"):
        src = str(img.get("src", "")).strip()
        if not src:
            continue
        resolved = _safe_url(src, base, fallback="")
        if resolved:
            urls.append(resolved)
    return urls


def _detail_published_at(soup: BeautifulSoup, now: datetime | None) -> datetime | None:
    """Prefer the exact publish timestamp in ``#doc-tabs-detail``; fall back to updated hint."""
    for dt in soup.select(".mod_media-detail dl dt"):
        if _text(dt) == "發布時間":
            dd = dt.find_next_sibling("dd")
            if dd is not None and (parsed := _lenient_datetime(_text(dd), now)) is not None:
                return parsed
    hint = _text(soup.select_one(".mod_media-docTitle .ext2.fs-hint"))
    updated = _UPDATED.search(hint) if hint else None
    return _lenient_datetime(updated.group(1), now) if updated else None


def parse_material_detail(
    html: str,
    material_id: str,
    base_url: str = DEFAULT_BASE_URL,
    now: datetime | None = None,
) -> MaterialItem:
    """Parse a single material page ``/media/doc/{material_id}``.

    ``content`` is Markdown (absolute URLs, credential parameters removed).

    Raises:
        ValueError: if the page is not a material page or has no title.
    """
    soup = BeautifulSoup(html, "lxml")
    title_el = soup.select_one(".mod_media-docTitle h2 .title")
    title = _text(title_el)
    if title is None:
        raise ValueError(f"Not an ee-class material page or title missing: {material_id!r}.")

    page_url = _material_page(base_url, material_id)

    # The sidebar tree lists this page with its type icon (推測: the same icon set as the list).
    node = soup.find("li", class_="xtree-node", attrs={"data-id": material_id})
    if node is None:
        doc_link = soup.find("a", href=f"/media/doc/{material_id}")
        node = doc_link.find_parent("li", class_="xtree-node") if doc_link else None
    material_type = _type_from_icon(node) if node is not None else MaterialType.PAGE

    body = soup.select_one(".mod_mediaDoc-show .fs-block-body")
    content = html_to_markdown(body, base_url) if body is not None else None

    attachments = _parse_attachments(soup, base_url, page_url)

    return MaterialItem(
        id=material_id,
        title=title,
        type=material_type,
        source=MaterialSource.MATERIAL,
        published_at=_detail_published_at(soup, now),
        url=page_url,
        content=content,
        attachments=attachments,
        main_file=None,
    )
