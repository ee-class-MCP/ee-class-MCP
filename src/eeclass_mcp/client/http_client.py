"""Async httpx client with PHPSESSID cookie management, re-auth, and attachment downloads.

Maintained by the Headless Browser team.
"""

import asyncio
import logging
import re
from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

import httpx
from pydantic import SecretStr

from eeclass_mcp.client.browser_form import open_and_press, open_report_form
from eeclass_mcp.client.protocol import (
    AssignmentSubmissionResult,
    AuthenticationError,
    AuthProvider,
    EeClassClientError,
    ExistingAttachmentPolicy,
    SessionExpiredError,
)
from eeclass_mcp.client.report_actions import delete_draft, submit, withdraw
from eeclass_mcp.client.report_form import PressOutcome, ReportForm
from eeclass_mcp.client.save_draft import save_draft
from eeclass_mcp.config import Settings
from eeclass_mcp.models.auth import AuthStatus
from eeclass_mcp.models.download import DownloadedFile

logger = logging.getLogger(__name__)

_FILENAME_STAR_RE = re.compile(r"filename\*\s*=\s*(?:UTF-8|utf-8)''([^;\r\n]+)")
_FILENAME_RE = re.compile(r'filename\s*=\s*"?([^";\r\n]+)"?')


def _sanitize_filename(raw_name: str) -> str:
    """Strip directory components and unsafe characters from a downloaded filename."""
    # Replace backslashes first so Windows/Unix traversal segments are both flattened.
    basename = Path(raw_name.replace("\\", "/")).name.strip()
    if not basename or basename in {".", ".."}:
        return "downloaded_file"
    # Replace characters illegal on Windows/POSIX filesystems.
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", basename)


def _extract_filename(response: httpx.Response, fallback_url: str) -> str:
    """Determine a safe filename from Content-Disposition or the request URL."""
    disposition = response.headers.get("content-disposition", "")
    if match := _FILENAME_STAR_RE.search(disposition):
        return _sanitize_filename(unquote(match.group(1)))
    if match := _FILENAME_RE.search(disposition):
        return _sanitize_filename(unquote(match.group(1)))

    url_path = urlparse(str(response.url) or fallback_url).path
    candidate = Path(url_path).name
    return _sanitize_filename(unquote(candidate)) if candidate else "downloaded_file"


def _resolve_unique_path(directory: Path, filename: str) -> Path:
    """Avoid overwriting existing files by appending a numeric suffix when needed."""
    candidate = directory / filename
    if not candidate.exists():
        return candidate

    stem = candidate.stem
    suffix = candidate.suffix
    counter = 1
    while True:
        numbered = directory / f"{stem}_{counter}{suffix}"
        if not numbered.exists():
            return numbered
        counter += 1


class HttpxEeClassClient:
    """HTTP client backed by httpx.AsyncClient and an AuthProvider for PHPSESSID cookies."""

    def __init__(
        self,
        settings: Settings,
        auth_provider: AuthProvider,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._auth_provider = auth_provider
        self._base_url = settings.base_url.rstrip("/")
        self._client = http_client or httpx.AsyncClient(
            base_url=self._base_url,
            timeout=settings.request_timeout,
            follow_redirects=True,
            http2=True,
        )
        self._owns_client = http_client is None
        self._cookie_domain = urlparse(self._base_url).hostname or ""

        # Authentication state; only modified while holding _auth_lock.
        self._auth_lock = asyncio.Lock()
        self._authenticated = False
        self._logged_out = False
        self._current_username: str | None = None
        # Set only when the active account differs from the one in settings.
        self._runtime_username: str | None = None
        self._runtime_password: SecretStr | None = None
        self._session_cookies: dict[str, str] = {}
        # Incremented per login so a request can tell whether its session was already replaced.
        self._session_version = 0
        # Never resubmitted: NCU may lock an account after repeated wrong passwords.
        self._rejected_credentials: set[tuple[str, SecretStr]] = set()
        self.browser_artifacts_dir: Path | None = None
        """Where a failed report-form run saves a screenshot and trace; ``None`` saves nothing."""

    async def login(self, username: str, password: str) -> None:
        """Log in with the given credentials; on failure the current session is kept."""
        username = username.strip()
        if not username or not password:
            raise AuthenticationError("Username and password must not be empty.")

        secret = SecretStr(password)
        async with self._auth_lock:
            await self._authenticate(username, secret)
            is_env = (username, secret) == self._env_credentials()
            self._runtime_username = None if is_env else username
            self._runtime_password = None if is_env else secret
            self._logged_out = False

    async def logout(self) -> None:
        """Forget the session and in-memory credentials, and block automatic re-login.

        This is local only: the session on the ee-class server lasts until it expires.
        """
        async with self._auth_lock:
            self._client.cookies.clear()
            self._session_cookies = {}
            self._runtime_username = None
            self._runtime_password = None
            self._current_username = None
            self._rejected_credentials.clear()
            self._authenticated = False
            self._logged_out = True

    def get_auth_status(self) -> AuthStatus:
        """Return the login state and where the credentials for the next login come from."""
        if self._logged_out:
            source = "none"
        elif self._runtime_username is not None:
            source = "runtime"
        else:
            source = "env" if all(self._env_credentials()) else "none"
        return AuthStatus(
            authenticated=self._authenticated,
            username=self._current_username if self._authenticated else None,
            credential_source=source,
        )

    async def ensure_authenticated(self, *, force: bool = False) -> None:
        """Ensure a session is loaded; ``force`` replaces the current one."""
        if force:
            await self._renew_session(self._session_version)
        elif not self._authenticated:
            await self._renew_session(None)

    async def _renew_session(self, stale_version: int | None) -> None:
        """Log in again unless another task already replaced session ``stale_version``."""
        async with self._auth_lock:
            if self._logged_out:
                raise AuthenticationError("Logged out. Call login before making requests.")
            if self._authenticated and self._session_version != stale_version:
                # A late response from the old session may have overwritten the new cookies.
                self._load_session_cookies()
                return

            self._authenticated = False
            if self._runtime_username is not None and self._runtime_password is not None:
                await self._authenticate(self._runtime_username, self._runtime_password)
            else:
                await self._authenticate(*self._env_credentials())

    async def _authenticate(self, username: str, password: SecretStr) -> None:
        """Obtain and activate a new session. The caller must hold ``_auth_lock``."""
        credentials = (username, password)
        if credentials in self._rejected_credentials:
            raise AuthenticationError(
                "These credentials were already rejected and will not be tried again. "
                "Correct them in .env, then restart the server."
            )

        logger.info("Authenticating session...")
        try:
            cookies = await self._auth_provider.login(
                username=username, password=password.get_secret_value()
            )
        except AuthenticationError:
            if username and password:
                self._rejected_credentials.add(credentials)
            raise

        self._session_cookies = cookies
        self._load_session_cookies()
        self._current_username = username
        self._session_version += 1
        self._authenticated = True
        logger.debug("Injected %d session cookies into httpx client.", len(cookies))

    def _load_session_cookies(self) -> None:
        self._client.cookies.clear()
        for name, value in self._session_cookies.items():
            # Without a domain, httpx would also send the session to external sites.
            self._client.cookies.set(name, value, domain=self._cookie_domain)

    def _env_credentials(self) -> tuple[str, SecretStr]:
        return self._settings.username.strip(), self._settings.password

    def _is_session_expired(self, response: httpx.Response) -> bool:
        """Detect if ee-class rejected the session or redirected back to the login page.

        TODO(browser-team): Refine these checks with real NCU ee-class behavior
        (e.g. specific login URL path or JSON error payload).
        """
        if urlparse(str(response.url)).hostname != self._cookie_domain:
            return False
        if response.status_code in {401, 403}:
            return True
        final_path = urlparse(str(response.url)).path.lower()
        return "/index/login" in final_path

    async def get_html(self, path: str) -> str:
        """Fetch an authenticated HTML page, automatically re-logging in once on expiry."""
        await self.ensure_authenticated()

        target = (
            path
            if path.startswith(("http://", "https://"))
            else urljoin(f"{self._base_url}/", path.lstrip("/"))
        )
        session_version = self._session_version
        response = await self._client.get(target)

        if self._is_session_expired(response):
            logger.warning("Session expired while requesting %s; attempting re-login.", target)
            await self._renew_session(session_version)
            response = await self._client.get(target)
            if self._is_session_expired(response):
                raise SessionExpiredError(
                    f"Session remained unauthenticated after re-login for {target}"
                )

        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise EeClassClientError(
                f"HTTP {exc.response.status_code} while requesting {target}"
            ) from exc

        return response.text

    async def download_file(
        self,
        url_or_path: str,
        filename: str | None = None,
    ) -> DownloadedFile:
        """Stream an attachment directly into settings.download_dir."""
        await self.ensure_authenticated()

        download_dir = self._settings.download_dir.resolve()
        download_dir.mkdir(parents=True, exist_ok=True)

        target = (
            url_or_path
            if url_or_path.startswith(("http://", "https://"))
            else urljoin(f"{self._base_url}/", url_or_path.lstrip("/"))
        )

        session_version = self._session_version
        for attempt in range(2):
            if attempt > 0:
                # Done here rather than inside the stream block so that the expired response is
                # closed instead of holding its connection open during the browser login.
                logger.warning("Session expired during download of %s; re-logging in.", target)
                await self._renew_session(session_version)
            session_version = self._session_version
            async with self._client.stream("GET", target) as response:
                if self._is_session_expired(response):
                    if attempt == 0:
                        continue
                    raise SessionExpiredError(
                        f"Session remained unauthenticated after re-login for {target}"
                    )

                try:
                    response.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    raise EeClassClientError(
                        f"HTTP {exc.response.status_code} while downloading {target}"
                    ) from exc

                safe_name = (
                    _sanitize_filename(filename)
                    if filename
                    else _extract_filename(response, target)
                )
                dest_path = _resolve_unique_path(download_dir, safe_name)

                size_bytes = 0
                with dest_path.open("wb") as fp:
                    async for chunk in response.aiter_bytes():
                        fp.write(chunk)
                        size_bytes += len(chunk)

                content_type = response.headers.get("content-type")
                logger.info("Downloaded %s (%d bytes) -> %s", safe_name, size_bytes, dest_path)
                return DownloadedFile(
                    filename=dest_path.name,
                    saved_path=str(dest_path),
                    size_bytes=size_bytes,
                    content_type=content_type,
                    source_url=str(response.url),
                )

        raise SessionExpiredError(f"Failed to download {target} after re-authentication.")

    async def save_assignment_draft(
        self,
        assignment_id: str,
        *,
        title: str | None = None,
        content: str | None = None,
        file_paths: Sequence[Path | str] | None = None,
        existing_attachment_policy: ExistingAttachmentPolicy | None = None,
    ) -> AssignmentSubmissionResult:
        """Save or update one assignment draft without submitting it (see ``EeClassClient``)."""
        return await save_draft(
            self.get_html,
            self._open_report_form,
            assignment_id,
            title=title,
            content=content,
            file_paths=file_paths,
            existing_attachment_policy=existing_attachment_policy,
        )

    async def submit_assignment(
        self,
        assignment_id: str,
        *,
        title: str | None = None,
        content: str | None = None,
        file_paths: Sequence[Path | str] | None = None,
        existing_attachment_policy: ExistingAttachmentPolicy | None = None,
    ) -> AssignmentSubmissionResult:
        """Submit one assignment, writing the given values first (see ``EeClassClient``)."""
        return await submit(
            self.get_html,
            self._open_report_form,
            self._press_report_button,
            assignment_id,
            title=title,
            content=content,
            file_paths=file_paths,
            existing_attachment_policy=existing_attachment_policy,
        )

    async def withdraw_assignment(
        self,
        assignment_id: str,
    ) -> AssignmentSubmissionResult:
        """Withdraw one submitted assignment back into a draft (see ``EeClassClient``)."""
        return await withdraw(self.get_html, self._press_report_button, assignment_id)

    async def delete_assignment_draft(
        self,
        assignment_id: str,
    ) -> AssignmentSubmissionResult:
        """Delete the draft of one assignment at once (see ``EeClassClient``)."""
        return await delete_draft(self.get_html, self._press_report_button, assignment_id)

    def _export_eeclass_cookies(self) -> dict[str, str]:
        # Called after get_html, so the jar already holds the current ee-class session cookies.
        host = self._cookie_domain.lower()
        cookies: dict[str, str] = {}
        for cookie in self._client.cookies.jar:
            if cookie.value is None:
                continue
            domain = (cookie.domain or "").lstrip(".").lower()
            if (
                not domain
                or host == domain
                or (cookie.domain.startswith(".") and host.endswith(f".{domain}"))
            ):
                cookies[cookie.name] = cookie.value
        return cookies

    def _open_report_form(
        self, page_path: str, button: str
    ) -> AbstractAsyncContextManager[ReportForm]:
        return open_report_form(
            self._base_url,
            self._export_eeclass_cookies(),
            page_path,
            button,
            headless=self._settings.headless,
            timeout_ms=self._settings.request_timeout * 1000,
            artifacts_dir=self.browser_artifacts_dir,
        )

    async def _press_report_button(
        self, page_path: str, button: str, confirm_text: str
    ) -> PressOutcome:
        return await open_and_press(
            self._base_url,
            self._export_eeclass_cookies(),
            page_path,
            button,
            confirm_text,
            headless=self._settings.headless,
            timeout_ms=self._settings.request_timeout * 1000,
            artifacts_dir=self.browser_artifacts_dir,
        )

    async def close(self) -> None:
        """Close the underlying httpx.AsyncClient if owned by this instance."""
        if self._owns_client:
            await self._client.aclose()
