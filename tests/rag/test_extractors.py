"""Offline unit tests for RAG attachment extractors."""

import io
from pathlib import Path

from eeclass_mcp.models.attachment import Attachment
from eeclass_mcp.rag.extractors import (
    build_default_extractor_registry,
    is_unexpected_html,
    parse_human_size_bytes,
)


def _att(filename: str, att_id: str = "1", size: str | None = None) -> Attachment:
    return Attachment(
        id=att_id,
        filename=filename,
        download_url=f"https://ncueeclass.ncu.edu.tw/filedownload/{att_id}",
        file_size=size,
    )


def test_parse_human_size_bytes() -> None:
    assert parse_human_size_bytes("120 B") == 120
    assert parse_human_size_bytes("(15.5 KB)") == int(15.5 * 1024)
    assert parse_human_size_bytes("25 MB") == 25 * 1024 * 1024
    assert parse_human_size_bytes("1.5 GB") == int(1.5 * 1024**3)
    assert parse_human_size_bytes("unknown") is None
    assert parse_human_size_bytes(None) is None


def test_is_unexpected_html(tmp_path: Path) -> None:
    fake_pdf = tmp_path / "doc.pdf"
    fake_pdf.write_text("<!DOCTYPE html><html>login</html>", encoding="utf-8")
    assert is_unexpected_html(fake_pdf, "application/pdf", ".pdf") is True

    real_html = tmp_path / "page.html"
    real_html.write_text("<!DOCTYPE html><html>ok</html>", encoding="utf-8")
    assert is_unexpected_html(real_html, "text/html", ".html") is False

    bin_pdf = tmp_path / "real.pdf"
    bin_pdf.write_bytes(b"%PDF-1.4\n...")
    assert is_unexpected_html(bin_pdf, "application/pdf", ".pdf") is False
    assert is_unexpected_html(bin_pdf, "text/html; charset=utf-8", ".pdf") is True


def test_unsupported_extensions_are_ignored() -> None:
    registry = build_default_extractor_registry()
    for name in ("archive.zip", "video.mp4", "audio.mp3", "setup.exe", "old.doc", "old.ppt"):
        assert registry.find_extractor(_att(name)) is None


def test_plain_text_extractor_supports_utf8_and_big5(tmp_path: Path) -> None:
    registry = build_default_extractor_registry()

    utf8_file = tmp_path / "notes.md"
    utf8_file.write_text("# 期中考\n範圍第一章到第四章", encoding="utf-8")
    res_utf8 = registry.extract(utf8_file, _att("notes.md"))
    assert len(res_utf8.text_segments) == 1
    assert "範圍第一章到第四章" in res_utf8.text_segments[0].text

    big5_file = tmp_path / "readme.txt"
    big5_file.write_bytes("作業繳交須知".encode("cp950"))
    res_big5 = registry.extract(big5_file, _att("readme.txt"))
    assert len(res_big5.text_segments) == 1
    assert "作業繳交須知" in res_big5.text_segments[0].text


def test_image_extractor_returns_multimodal_image(tmp_path: Path) -> None:
    from PIL import Image

    img_path = tmp_path / "diagram.png"
    Image.new("RGB", (128, 128), color=(30, 120, 200)).save(img_path)

    registry = build_default_extractor_registry()
    res = registry.extract(img_path, _att("diagram.png"))
    assert res.text_segments == []
    assert len(res.images) == 1
    assert res.images[0].label == "[Image] diagram.png"
    assert res.images[0].image.mode == "RGB"


def test_docx_extractor_reads_paragraphs_and_tables(tmp_path: Path) -> None:
    from docx import Document

    path = tmp_path / "spec.docx"
    doc = Document()
    doc.add_paragraph("作業一：實作詞法分析器")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "項目"
    table.cell(0, 1).text = "佔分"
    table.cell(1, 0).text = "程式"
    table.cell(1, 1).text = "80%"
    doc.save(path)

    registry = build_default_extractor_registry()
    res = registry.extract(path, _att("spec.docx"))
    assert len(res.text_segments) == 1
    text = res.text_segments[0].text
    assert "作業一：實作詞法分析器" in text
    assert "程式 | 80%" in text


def test_pptx_extractor_reads_text_and_image_only_slides(tmp_path: Path) -> None:
    from PIL import Image
    from pptx import Presentation
    from pptx.util import Inches

    path = tmp_path / "slides.pptx"
    prs = Presentation()

    # Slide 1: rich text slide
    slide1 = prs.slides.add_slide(prs.slide_layouts[5])
    tb = slide1.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(2))
    tb.text_frame.text = "第一週課程介紹與評分標準說明，包含期中考與期末專案比例。"

    # Slide 2: image-only slide (no text)
    slide2 = prs.slides.add_slide(prs.slide_layouts[6])
    buf = io.BytesIO()
    Image.new("RGB", (200, 150), color=(200, 50, 50)).save(buf, format="PNG")
    buf.seek(0)
    slide2.shapes.add_picture(buf, Inches(1), Inches(1), Inches(3), Inches(2))

    prs.save(path)

    registry = build_default_extractor_registry()
    res = registry.extract(path, _att("slides.pptx"))
    assert len(res.text_segments) == 1
    assert res.text_segments[0].metadata["slide_number"] == 1
    assert "評分標準" in res.text_segments[0].text
    assert len(res.images) == 1
    assert res.images[0].metadata["slide_number"] == 2
