"""Playwright-based headless authentication provider for NCU ee-class.

Maintained by the Headless Browser team.
"""

import logging
from urllib.parse import urlparse

from playwright.async_api import Page, async_playwright

from eeclass_mcp.client.protocol import AuthenticationError, EeClassClientError
from eeclass_mcp.config import Settings

logger = logging.getLogger(__name__)

_LOGIN_PATH = "/index/login"
_ACCOUNT_INPUT = "#login_form input[name=account]"
_PASSWORD_INPUT = "#login_form input[name=password]"
_SUBMIT_BUTTON = "#login_form button[type=submit]"
_LOGIN_WAIT_SECONDS = 15
_POLL_INTERVAL_MS = 500


class PlaywrightAuthProvider:
    """Authenticate against NCU ee-class via headless Chromium and export session cookies."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._base_url = settings.base_url.rstrip("/")

    async def login(
        self,
        username: str | None = None,
        password: str | None = None,
    ) -> dict[str, str]:
        """Log in and return the ee-class cookies, including PHPSESSID.

        The configured credentials are used only when neither argument is given, so one
        account's username is never combined with another account's password.

        Raises:
            AuthenticationError: Credentials are missing or were rejected by ee-class.
            EeClassClientError: Login could not be completed for any other reason.
        """
        if username is None and password is None:
            username = self._settings.username
            password = self._settings.password.get_secret_value()
        username = (username or "").strip()
        if not username or not password:
            raise AuthenticationError(
                "Missing credentials. Set EECLASS_USERNAME and EECLASS_PASSWORD in .env, "
                "then restart the server."
            )

        logger.info(
            "Launching Playwright (headless=%s) to authenticate at %s",
            self._settings.headless,
            self._base_url,
        )
        failure: str | None = None
        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=self._settings.headless)
                try:
                    context = await browser.new_context()
                    page = await context.new_page()
                    await self._submit_login_form(page, username, password)
                    cookies = await context.cookies(self._base_url)
                finally:
                    await browser.close()
        except EeClassClientError:
            raise
        except Exception as exc:
            failure = type(exc).__name__
        if failure is not None:
            # Playwright errors quote the typed password in their call log. Raising outside the
            # except block keeps the original out of __context__ as well as the traceback.
            raise EeClassClientError(
                f"Browser login could not be completed ({failure}). Check the network "
                "connection and that Chromium is installed (uv run playwright install chromium)."
            )

        cookie_map = {cookie["name"]: cookie["value"] for cookie in cookies}
        if "PHPSESSID" not in cookie_map:
            raise EeClassClientError("Login completed without acquiring a PHPSESSID cookie.")

        logger.info("Successfully acquired session cookies (%d cookies).", len(cookie_map))
        return cookie_map

    async def _submit_login_form(self, page: Page, username: str, password: str) -> None:
        """Submit the form and return once ee-class has left the login page."""
        await page.goto(f"{self._base_url}{_LOGIN_PATH}", wait_until="domcontentloaded")
        await page.fill(_ACCOUNT_INPUT, username)
        await page.fill(_PASSWORD_INPUT, password)
        await page.click(_SUBMIT_BUTTON)

        # ee-class may ask whether to log out other devices. Only "保持登入" (keep login) is
        # ever clicked; exact=True avoids matching the "保持登入狀態" checkbox. If the dialog
        # repeats the text, its button comes after the title, hence the last visible match.
        keep_login = page.get_by_text("保持登入", exact=True).filter(visible=True).last
        keep_login_clicked = False
        for _ in range(_LOGIN_WAIT_SECONDS * 1000 // _POLL_INTERVAL_MS):
            await page.wait_for_timeout(_POLL_INTERVAL_MS)
            if self._is_ee_class_url(page.url) and not self._is_login_page(page.url):
                return
            if not keep_login_clicked and await keep_login.is_visible():
                await keep_login.click()
                keep_login_clicked = True

        # PHPSESSID cannot tell success from failure: merely opening the login page sets it.
        if self._is_login_page(page.url):
            raise AuthenticationError(
                f"ee-class did not accept the login within {_LOGIN_WAIT_SECONDS} seconds; "
                "the credentials were probably rejected."
            )
        raise EeClassClientError("Login ended on an unexpected page.")

    def _is_ee_class_url(self, url: str) -> bool:
        # Excludes captive portals and browser error pages such as chrome-error://.
        return urlparse(url).hostname == urlparse(self._base_url).hostname

    def _is_login_page(self, url: str) -> bool:
        return self._is_ee_class_url(url) and _LOGIN_PATH in urlparse(url).path.lower()
