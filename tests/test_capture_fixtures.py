"""Tests for scripts/capture_fixtures.py (offline; no .env, no network)."""

import importlib.util
import sys
from pathlib import Path

import pytest

from eeclass_mcp.config import Settings

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "capture_fixtures.py"
_spec = importlib.util.spec_from_file_location("capture_fixtures", _SCRIPT)
cf = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cf)

STUDENT_ID = "112500000"
NAME = "王小明"


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None, username=STUDENT_ID, password="unused")


# --- fixture_name / check_unique_names -------------------------------------------


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/dashboard", "dashboard"),
        ("/dashboard/latestEvent", "dashboard_latestEvent"),
        ("/course/homeworkList/40286", "course_homeworkList_40286"),
        ("/bulletin/content/?id=1&pageId=x", "bulletin_content"),
        ("/", "index"),
    ],
)
def test_fixture_name(path: str, expected: str) -> None:
    assert cf.fixture_name(path) == expected


def test_paths_differing_only_in_query_are_refused() -> None:
    with pytest.raises(cf.CaptureError, match="bulletin_content"):
        cf.check_unique_names(["/bulletin/content/?id=1", "/bulletin/content/?id=2"])


# --- anonymize ---------------------------------------------------------------------


def test_session_tokens_are_redacted() -> None:
    html = (
        '<a href=\'/x?a=1&ajaxAuth=abc123\'>x</a><script>var o={"ajaxAuth":"q9"};</script>'
        "<a href='/filedownload/9?auth=XyZ&x=1'>f</a>"
        '<input type="hidden" name="anticsrf" value="t1">'
        '<input value="t2" type="hidden" name="anticsrf">'
        "<script>PHPSESSID=s3cr3t;</script>"
    )
    out = cf.anonymize(html, "", [])
    for secret in ("abc123", "q9", "XyZ", "t1", "t2", "s3cr3t"):
        assert secret not in out
    assert out.count("REDACTED") == 6


def test_contact_details_and_ids() -> None:
    html = "a.b@ncu.edu.tw 0912345678 userId=42 \"poster\":7 ouid: '9'"
    out = cf.anonymize(html, "", [])
    assert out == "redacted@example.com 0900000000 userId=0 \"poster\":0 ouid: '0'"


def test_download_hash_keeps_the_path() -> None:
    # Regression: rf"\1{HASH}" was read as the octal escape \100 ('@').
    out = cf.anonymize("/download/abcdef0123456789abcd /sysdata/a/b/0123456789abcdef", "", [])
    assert out == "/download/0000000000000000 /sysdata/a/b/0000000000000000"


def test_student_id_and_names_longest_first() -> None:
    out = cf.anonymize(f"{NAME} {STUDENT_ID} 小明", STUDENT_ID, ["小明", NAME])
    assert out == "使用者01 100000000 使用者02"


def test_discussion_authors_and_titles() -> None:
    item = (
        "<div class='icon pull-right'><span class='fs-hint'  >({author})</span></div>"
        "<a  href='/course/courseDiscuss/{n}' title='t'><span class='i'></span> "
        "<span class='text '>{title}</span></a>"
    )
    html = item.format(author="陳大文", n=1, title="找組員林同學") + item.format(
        author="李四", n=2, title="11/20 簡報"
    )
    out = cf.anonymize(html, "", [NAME])
    assert "陳大文" not in out and "李四" not in out and "林同學" not in out
    assert "(使用者02)" in out and "(使用者03)" in out
    assert "測試討論 1" in out and "測試討論 2" in out


def test_level_and_points() -> None:
    html = "<div>等級 7</div><span class='text'>7537 分 <span class='fal fa-chevron-right'>"
    out = cf.anonymize(html, "", [])
    assert "等級 0" in out and ">0 分 <span" in out and "7537" not in out


def test_find_leaks() -> None:
    assert cf.find_leaks("hello 王小明", [STUDENT_ID, NAME, ""]) == [NAME]


# --- capture ------------------------------------------------------------------------


class FakeClient:
    def __init__(self, pages: dict[str, str], fail: bool = False) -> None:
        self.pages = pages
        self.fail = fail
        self.closed = False

    async def get_html(self, path: str) -> str:
        if self.fail:
            raise RuntimeError("network down")
        return self.pages[path]

    async def download_file(self, url_or_path, filename=None):  # pragma: no cover
        raise NotImplementedError

    async def close(self) -> None:
        self.closed = True


async def test_capture_requires_a_name(tmp_path: Path, settings: Settings) -> None:
    with pytest.raises(cf.CaptureError, match="--redact"):
        await cf.capture(
            ["/dashboard"], ["  "], offline=True, settings=settings, fixture_dir=tmp_path
        )
    assert list(tmp_path.iterdir()) == []


async def test_capture_collision_writes_nothing(tmp_path: Path, settings: Settings) -> None:
    with pytest.raises(cf.CaptureError):
        await cf.capture(
            ["/a/?id=1", "/a/?id=2"], [NAME], offline=True, settings=settings, fixture_dir=tmp_path
        )
    assert list(tmp_path.iterdir()) == []


async def test_capture_online(tmp_path: Path, settings: Settings) -> None:
    client = FakeClient({"/dashboard": f"<p>{NAME} {STUDENT_ID}</p>"})
    code = await cf.capture(
        ["/dashboard"],
        [NAME],
        offline=False,
        settings=settings,
        fixture_dir=tmp_path,
        client_factory=lambda _: client,
    )
    assert code == 0
    assert (tmp_path / "raw" / "dashboard.html").read_text(encoding="utf-8") == (
        f"<p>{NAME} {STUDENT_ID}</p>"
    )
    assert (tmp_path / "dashboard.html").read_text(encoding="utf-8") == "<p>使用者01 100000000</p>"
    assert client.closed


async def test_capture_offline_reads_raw(tmp_path: Path, settings: Settings) -> None:
    (tmp_path / "raw").mkdir()
    (tmp_path / "raw" / "dashboard.html").write_text(f"<b>{NAME}</b>", encoding="utf-8")
    code = await cf.capture(
        ["/dashboard"],
        [NAME],
        offline=True,
        settings=settings,
        fixture_dir=tmp_path,
        client_factory=lambda _: pytest.fail("offline mode must not create a client"),
    )
    assert code == 0
    assert (tmp_path / "dashboard.html").read_text(encoding="utf-8") == "<b>使用者01</b>"


async def test_capture_withholds_page_with_leak(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cf, "anonymize", lambda html, student_id, names: html)
    client = FakeClient({"/dashboard": f"<p>{NAME}</p>"})
    code = await cf.capture(
        ["/dashboard"],
        [NAME],
        offline=False,
        settings=settings,
        fixture_dir=tmp_path,
        client_factory=lambda _: client,
    )
    assert code == 1
    assert not (tmp_path / "dashboard.html").exists()


async def test_capture_closes_client_on_error(tmp_path: Path, settings: Settings) -> None:
    client = FakeClient({}, fail=True)
    with pytest.raises(RuntimeError):
        await cf.capture(
            ["/dashboard"],
            [NAME],
            offline=False,
            settings=settings,
            fixture_dir=tmp_path,
            client_factory=lambda _: client,
        )
    assert client.closed


def test_cli_requires_redact(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["capture_fixtures.py", "/dashboard"])
    with pytest.raises(SystemExit) as exc:
        cf.main()
    assert exc.value.code == 2
