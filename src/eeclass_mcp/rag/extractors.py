"""Attachment extractors for common text, office, PDF, and image file types.

Unsupported extensions (archives, binaries, media, legacy .doc/.ppt) are skipped cleanly.
Images and image-only PDF/PPTX pages are emitted as ``ExtractedImageItem`` instances so
EmbeddingGemma 2 can embed them natively into the shared 512-dim vector space.
"""

import io
import logging
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from eeclass_mcp.models.attachment import Attachment

from .models import ExtractedContent, ExtractedImageItem, ExtractedTextSegment
from .protocol import AttachmentExtractor

logger = logging.getLogger(__name__)

MAX_IMAGES_PER_DOCUMENT: Final[int] = 50
MAX_PDF_PAGES: Final[int] = 300
MIN_IMAGE_DIMENSION: Final[int] = 64
MIN_SLIDE_TEXT_CHARS: Final[int] = 40

TEXT_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {
        ".txt",
        ".md",
        ".markdown",
        ".csv",
        ".tsv",
        ".json",
        ".yaml",
        ".yml",
        ".xml",
        ".sql",
        ".py",
        ".c",
        ".h",
        ".cpp",
        ".hpp",
        ".java",
        ".js",
        ".ts",
        ".html",
        ".htm",
        ".css",
        ".sh",
        ".bat",
        ".ps1",
        ".rs",
        ".go",
    }
)
IMAGE_EXTENSIONS: Final[frozenset[str]] = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp"})

_SIZE_PATTERN = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(B|KB|KIB|MB|MIB|GB|GIB)?\s*$", re.IGNORECASE)
_SIZE_MULTIPLIERS: Final[dict[str, float]] = {
    "B": 1,
    "KB": 1024,
    "KIB": 1024,
    "MB": 1024**2,
    "MIB": 1024**2,
    "GB": 1024**3,
    "GIB": 1024**3,
}
_HTML_SNIFF_PREFIXES: Final[tuple[bytes, ...]] = (b"<!doctype html", b"<html", b"<?xml")
_TEXT_ENCODINGS: Final[tuple[str, ...]] = ("utf-8-sig", "utf-8", "cp950", "big5", "latin-1")


def attachment_ext(attachment: Attachment) -> str:
    """Return the lowercased file extension (including leading dot) for ``attachment``."""
    return Path(attachment.filename).suffix.lower()


def parse_human_size_bytes(size_text: str | None) -> int | None:
    """Parse ee-class size hints like ``'15.5 KB'`` or ``'2.1 MB'`` into bytes."""
    if not size_text:
        return None
    cleaned = size_text.strip().strip("()")
    match = _SIZE_PATTERN.match(cleaned)
    if not match:
        return None
    value = float(match.group(1))
    unit = (match.group(2) or "B").upper()
    return int(value * _SIZE_MULTIPLIERS[unit])


def is_unexpected_html(file_path: Path, content_type: str | None, ext: str) -> bool:
    """Return True when a non-HTML attachment resolved to an HTML error/login page."""
    if ext in {".html", ".htm", ".xml"}:
        return False
    if content_type and "text/html" in content_type.lower():
        return True
    try:
        head = file_path.read_bytes()[:256].lstrip().lower()
    except OSError:
        return False
    return head.startswith(_HTML_SNIFF_PREFIXES)


def _decode_text_bytes(raw: bytes) -> str:
    for encoding in _TEXT_ENCODINGS:
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _load_pil_rgb(blob: bytes):
    """Decode raw image bytes into an RGB PIL image, rejecting tiny icons."""
    from PIL import Image

    with Image.open(io.BytesIO(blob)) as img:
        width, height = img.size
        if width < MIN_IMAGE_DIMENSION or height < MIN_IMAGE_DIMENSION:
            return None
        return img.convert("RGB")


class PlainTextExtractor:
    """Extracts UTF-8 / Big5 plain-text and source-code files."""

    def supports(self, attachment: Attachment) -> bool:
        return attachment_ext(attachment) in TEXT_EXTENSIONS

    def extract(self, file_path: Path, attachment: Attachment) -> ExtractedContent:
        text = _decode_text_bytes(file_path.read_bytes()).strip()
        if not text:
            return ExtractedContent()
        return ExtractedContent(
            text_segments=[
                ExtractedTextSegment(
                    text=text,
                    metadata={"ext": attachment_ext(attachment)},
                )
            ]
        )


class ImageExtractor:
    """Loads standalone image files for native EmbeddingGemma 2 visual embedding."""

    def supports(self, attachment: Attachment) -> bool:
        return attachment_ext(attachment) in IMAGE_EXTENSIONS

    def extract(self, file_path: Path, attachment: Attachment) -> ExtractedContent:
        from PIL import Image

        with Image.open(file_path) as img:
            rgb = img.convert("RGB")
        return ExtractedContent(
            images=[
                ExtractedImageItem(
                    image=rgb,
                    label=f"[Image] {attachment.filename}",
                    metadata={"ext": attachment_ext(attachment)},
                )
            ]
        )


class PdfExtractor:
    """Extracts per-page text from PDFs and falls back to embedded images on scanned pages."""

    def supports(self, attachment: Attachment) -> bool:
        return attachment_ext(attachment) == ".pdf"

    def extract(self, file_path: Path, attachment: Attachment) -> ExtractedContent:
        from pypdf import PdfReader

        reader = PdfReader(str(file_path))
        if reader.is_encrypted:
            logger.warning("Skipping encrypted PDF attachment: %s", attachment.filename)
            return ExtractedContent()

        segments: list[ExtractedTextSegment] = []
        images: list[ExtractedImageItem] = []

        for page_num, page in enumerate(reader.pages[:MAX_PDF_PAGES], start=1):
            text = (page.extract_text() or "").strip()
            if text:
                segments.append(
                    ExtractedTextSegment(
                        text=text,
                        metadata={"ext": ".pdf", "page_number": page_num},
                    )
                )
                continue

            if len(images) >= MAX_IMAGES_PER_DOCUMENT:
                continue
            for img_idx, image_file in enumerate(getattr(page, "images", ()), start=1):
                if len(images) >= MAX_IMAGES_PER_DOCUMENT:
                    break
                try:
                    rgb = _load_pil_rgb(image_file.data)
                except Exception:
                    continue
                if rgb is None:
                    continue
                images.append(
                    ExtractedImageItem(
                        image=rgb,
                        label=f"[Image] {attachment.filename} (page {page_num}, img {img_idx})",
                        metadata={"ext": ".pdf", "page_number": page_num},
                    )
                )

        if len(reader.pages) > MAX_PDF_PAGES:
            logger.warning(
                "PDF %s has %d pages; truncated to first %d pages.",
                attachment.filename,
                len(reader.pages),
                MAX_PDF_PAGES,
            )
        return ExtractedContent(text_segments=segments, images=images)


class DocxExtractor:
    """Extracts paragraphs and Markdown-formatted tables from ``.docx`` files."""

    def supports(self, attachment: Attachment) -> bool:
        return attachment_ext(attachment) == ".docx"

    def extract(self, file_path: Path, attachment: Attachment) -> ExtractedContent:
        from docx import Document

        doc = Document(str(file_path))
        blocks: list[str] = []

        for para in doc.paragraphs:
            text = para.text.strip()
            if text:
                blocks.append(text)

        for table in doc.tables:
            for row in table.rows:
                cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
                if any(cells):
                    blocks.append(" | ".join(cells))

        combined = "\n\n".join(blocks).strip()
        if not combined:
            return ExtractedContent()
        return ExtractedContent(
            text_segments=[ExtractedTextSegment(text=combined, metadata={"ext": ".docx"})]
        )


class PptxExtractor:
    """Extracts per-slide text/tables and images from image-heavy ``.pptx`` slides."""

    def supports(self, attachment: Attachment) -> bool:
        return attachment_ext(attachment) == ".pptx"

    def extract(self, file_path: Path, attachment: Attachment) -> ExtractedContent:
        from pptx import Presentation
        from pptx.enum.shapes import MSO_SHAPE_TYPE

        prs = Presentation(str(file_path))
        segments: list[ExtractedTextSegment] = []
        images: list[ExtractedImageItem] = []

        for slide_num, slide in enumerate(prs.slides, start=1):
            parts: list[str] = []
            picture_blobs: list[bytes] = []

            for shape in slide.shapes:
                if shape.has_text_frame:
                    text = shape.text_frame.text.strip()
                    if text:
                        parts.append(text)
                if shape.has_table:
                    for row in shape.table.rows:
                        cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
                        if any(cells):
                            parts.append(" | ".join(cells))
                if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                    try:
                        picture_blobs.append(shape.image.blob)
                    except Exception:
                        continue

            slide_text = "\n".join(parts).strip()
            if slide_text:
                segments.append(
                    ExtractedTextSegment(
                        text=slide_text,
                        metadata={"ext": ".pptx", "slide_number": slide_num},
                    )
                )

            if len(slide_text) < MIN_SLIDE_TEXT_CHARS and picture_blobs:
                for img_idx, blob in enumerate(picture_blobs, start=1):
                    if len(images) >= MAX_IMAGES_PER_DOCUMENT:
                        break
                    try:
                        rgb = _load_pil_rgb(blob)
                    except Exception:
                        continue
                    if rgb is None:
                        continue
                    images.append(
                        ExtractedImageItem(
                            image=rgb,
                            label=(
                                f"[Image] {attachment.filename} (slide {slide_num}, img {img_idx})"
                            ),
                            metadata={"ext": ".pptx", "slide_number": slide_num},
                        )
                    )

        return ExtractedContent(text_segments=segments, images=images)


class AttachmentExtractorRegistry:
    """Dispatches downloaded attachments to the first matching ``AttachmentExtractor``."""

    def __init__(self, extractors: Sequence[AttachmentExtractor] = ()) -> None:
        self._extractors: list[AttachmentExtractor] = list(extractors)

    def register(self, extractor: AttachmentExtractor) -> None:
        """Append an extractor to the registry."""
        self._extractors.append(extractor)

    @property
    def has_extractors(self) -> bool:
        """Return True when at least one extractor is registered."""
        return bool(self._extractors)

    def find_extractor(self, attachment: Attachment) -> AttachmentExtractor | None:
        """Return the first extractor that supports ``attachment``, or ``None``."""
        for extractor in self._extractors:
            if extractor.supports(attachment):
                return extractor
        return None

    def extract(self, file_path: Path, attachment: Attachment) -> ExtractedContent:
        """Extract content from ``file_path`` using the first matching extractor."""
        extractor = self.find_extractor(attachment)
        if extractor is None:
            return ExtractedContent()
        return extractor.extract(file_path, attachment)


def build_default_extractor_registry() -> AttachmentExtractorRegistry:
    """Create the default registry for common text, PDF, Office, and image attachments."""
    return AttachmentExtractorRegistry(
        [
            PlainTextExtractor(),
            PdfExtractor(),
            DocxExtractor(),
            PptxExtractor(),
            ImageExtractor(),
        ]
    )
