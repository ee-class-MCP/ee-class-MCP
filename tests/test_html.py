from bs4 import BeautifulSoup

from eeclass_mcp.parsers._html import html_to_markdown

BASE = "https://ncueeclass.ncu.edu.tw"


def _md(html: str) -> str | None:
    el = BeautifulSoup(f"<div>{html}</div>", "lxml").div
    assert el is not None
    return html_to_markdown(el, BASE)


def test_empty_returns_none():
    assert _md("  <p> </p> ") is None


def test_javascript_link_keeps_text_only():
    assert _md('<a href="javascript:void(0)">按我</a>') == "按我"


def test_relative_image_is_absolutised_and_auth_removed():
    assert _md('<img src="/p.png?ajaxAuth=z&v=2" alt="圖">') == f"![圖]({BASE}/p.png?v=2)"


def test_does_not_mutate_input():
    el = BeautifulSoup('<div><a href="/x?ajaxAuth=1">a</a></div>', "lxml").div
    assert el is not None
    html_to_markdown(el, BASE)
    assert "ajaxAuth" in str(el)


def test_extra_blank_lines_collapsed():
    result = _md("<p>a</p><p></p><p></p><p>b</p>")
    assert result == "a\n\nb"


def test_every_credential_param_is_removed_from_links():
    result = _md('<a href="/media/doc/1?auth=A&anticsrf=B&AJAXAUTH=C&page=2">講義</a>')
    assert result == f"[講義]({BASE}/media/doc/1?page=2)"
