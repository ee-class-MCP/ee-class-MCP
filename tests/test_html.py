import pytest
from bs4 import BeautifulSoup

from eeclass_mcp.parsers._html import has_credential, html_to_markdown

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


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        ('<video src="/v?auth=S&page=2">影片</video>', f"[影片]({BASE}/v?page=2)"),
        ('<video><source src="/v?auth=S">影片</video>', f"[影片]({BASE}/v)"),
        (
            '<video src="/v" poster="/p.png?ajaxAuth=S">影片</video>',
            f"[![影片]({BASE}/p.png)]({BASE}/v)",
        ),
        ('<a href="/m#auth=S">講義</a>', f"[講義]({BASE}/m)"),
        ('<a href="/m?a=1;auth=S">講義</a>', f"[講義]({BASE}/m?a=1)"),
        ('<a href="/m?u=%2Fx%3Fauth%3DS">講義</a>', f"[講義]({BASE}/m?u=%2Fx)"),
        ('<a href="/m" title="/m?auth=S">講義</a>', f'[講義]({BASE}/m "/m")'),
    ],
)
def test_credentials_hidden_in_attributes_are_removed(html: str, expected: str):
    assert _md(html) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("請看 https://x.tw/m?ajaxAuth=S，謝謝", "請看 https://x.tw/m，謝謝"),
        ("https://x.tw/m?auth=A&amp;anticsrf=B&amp;page=2", "https://x.tw/m?page=2"),
        ("https://x.tw/m?page=2&amp;AUTH=A&amp;v=1", "https://x.tw/m?page=2&v=1"),
        ("https://x.tw/m?author=me&amp;oauth=1", "https://x.tw/m?author=me&oauth=1"),
    ],
)
def test_credentials_in_visible_urls_are_removed(text: str, expected: str):
    assert _md(f"<p>{text}</p>") == expected


def test_link_whose_text_is_a_credentialed_url():
    url = "https://x.tw/m?auth=S"
    assert _md(f'<a href="{url}">{url}</a>') == "<https://x.tw/m>"


def test_malformed_urls_keep_text_instead_of_failing():
    html = '<p>前 <a href="http://[bad">連結</a> <img src="http://[bad" alt="圖"> 後</p>'
    assert _md(html) == "前 連結 圖 後"


def test_comment_with_credential_stays_hidden():
    assert _md("<p>a<!-- /m?auth=S --></p>") == "a"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (f"{BASE}/filedownload/1", False),
        (f"{BASE}/filedownload/1?author=me&oauth=1", False),
        (f"{BASE}/filedownload/1?ajaxAuth=", True),
        (f"{BASE}/filedownload/1?a=1;auth=SECRET", True),
        (f"{BASE}/filedownload/1#auth=SECRET", True),
        (f"{BASE}/filedownload/1?u=%2Fx%3Fauth%3DSECRET", True),
        ("http://[bad", True),
    ],
)
def test_has_credential(url: str, expected: bool):
    assert has_credential(url) is expected
