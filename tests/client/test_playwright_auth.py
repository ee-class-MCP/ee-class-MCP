"""Offline tests for PlaywrightAuthProvider, using a scripted stand-in for the browser."""

import logging
import traceback

import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from eeclass_mcp.client import auth
from eeclass_mcp.client.auth import PlaywrightAuthProvider
from eeclass_mcp.client.protocol import AuthenticationError, EeClassClientError
from eeclass_mcp.config import Settings

BASE_URL = "https://eeclass.example"
LOGIN_URL = f"{BASE_URL}/index/login"
USERNAME = "env-user"
PASSWORD = "env-S3cret!"


class FakeBrowser:
    """Plays every Playwright role (manager, browser, context, page, locator) at once."""

    def __init__(self) -> None:
        self.url = "about:blank"
        self.filled: dict[str, str] = {}
        self.clicks: list[str] = []
        self.closed = False
        # Scenario knobs
        self.url_after_submit = f"{BASE_URL}/dashboard"
        self.asks_to_keep_login = False
        self.fill_error: Exception | None = None
        self.launch_error: Exception | None = None
        self.session_cookies = [{"name": "PHPSESSID", "value": "fake-session"}]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    @property
    def chromium(self):
        return self

    async def launch(self, **_):
        if self.launch_error:
            raise self.launch_error
        return self

    async def new_context(self):
        return self

    async def new_page(self):
        return self

    async def close(self):
        self.closed = True

    async def cookies(self, urls=None):
        assert urls == BASE_URL, "only ee-class cookies may be exported"
        return self.session_cookies

    async def goto(self, url, **_):
        self.url = url

    async def fill(self, selector, value):
        if self.fill_error:
            raise self.fill_error
        self.filled[selector] = value

    async def click(self, selector=None):
        self.clicks.append(selector or "keep-login")
        if selector is None or not self.asks_to_keep_login:
            self.url = self.url_after_submit

    async def wait_for_timeout(self, _):
        return None

    def get_by_text(self, text, *, exact):
        assert (text, exact) == ("保持登入", True)
        return self

    def filter(self, *, visible):
        assert visible is True
        return self

    @property
    def last(self):
        return self

    async def is_visible(self):
        return self.asks_to_keep_login and "keep-login" not in self.clicks


@pytest.fixture
def browser(monkeypatch) -> FakeBrowser:
    fake = FakeBrowser()
    monkeypatch.setattr(auth, "async_playwright", lambda: fake)
    return fake


def _provider(username: str = USERNAME, password: str = PASSWORD) -> PlaywrightAuthProvider:
    return PlaywrightAuthProvider(
        Settings(_env_file=None, base_url=BASE_URL, username=username, password=password)
    )


async def test_falls_back_to_settings(browser):
    assert await _provider().login() == {"PHPSESSID": "fake-session"}
    assert list(browser.filled.values()) == [USERNAME, PASSWORD]
    assert browser.closed


async def test_given_credentials_take_priority(browser):
    await _provider().login(username=" other ", password="other-pw")
    assert list(browser.filled.values()) == ["other", "other-pw"]


@pytest.mark.parametrize(
    ("settings", "args"),
    [
        (("", ""), {}),
        (("  ", "pw"), {}),
        (("user", ""), {}),
        # A partial pair must never be completed with another account's .env value.
        ((USERNAME, PASSWORD), {"username": "other"}),
        ((USERNAME, PASSWORD), {"password": "other"}),
    ],
)
async def test_missing_credentials(browser, settings, args):
    with pytest.raises(AuthenticationError, match=r"\.env"):
        await _provider(*settings).login(**args)
    assert browser.url == "about:blank"


async def test_keeps_other_devices_logged_in(browser):
    browser.asks_to_keep_login = True
    assert await _provider().login() == {"PHPSESSID": "fake-session"}
    assert browser.clicks[1:] == ["keep-login"]


async def test_staying_on_login_page_is_a_rejection_even_with_session_cookie(browser):
    browser.url_after_submit = LOGIN_URL
    with pytest.raises(AuthenticationError):
        await _provider().login()
    assert browser.closed


@pytest.mark.parametrize(
    "url",
    [
        "chrome-error://chromewebdata/",
        # A captive portal must not get correct credentials recorded as rejected.
        "https://portal.example/index/login",
        f"https://portal.example/?next={LOGIN_URL}",
    ],
)
async def test_unexpected_page_is_neither_success_nor_rejection(browser, url):
    browser.url_after_submit = url
    with pytest.raises(EeClassClientError) as exc_info:
        await _provider().login()
    assert not isinstance(exc_info.value, AuthenticationError)


async def test_missing_session_cookie_is_not_a_rejection(browser):
    browser.session_cookies = []
    with pytest.raises(EeClassClientError) as exc_info:
        await _provider().login()
    assert not isinstance(exc_info.value, AuthenticationError)


@pytest.mark.parametrize("error_type", [PlaywrightTimeoutError, PlaywrightError])
async def test_browser_failure_does_not_leak_password(browser, caplog, error_type):
    # Playwright's call log really contains the typed value.
    caplog.set_level(logging.DEBUG)
    browser.fill_error = error_type(f'Page.fill failed\nCall log:\n  - fill("{PASSWORD}")')
    with pytest.raises(EeClassClientError) as exc_info:
        await _provider().login()

    assert not isinstance(exc_info.value, AuthenticationError)
    assert exc_info.value.__context__ is None
    assert PASSWORD not in "".join(traceback.format_exception(exc_info.value))
    assert PASSWORD not in caplog.text
    assert browser.closed


async def test_browser_launch_failure_explains_how_to_install(browser):
    browser.launch_error = PlaywrightError("Executable doesn't exist")
    with pytest.raises(EeClassClientError, match="playwright install chromium") as exc_info:
        await _provider().login()
    assert not isinstance(exc_info.value, AuthenticationError)
