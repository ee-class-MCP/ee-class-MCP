"""Temporary login for the live integration tests only. 開 PR 前刪除（Q20）.

``client/auth.py`` still has placeholder selectors (another member's branch), so the live tests log
in the way the user's own sync script does. The account and password come from the Windows
Credential Manager (keyring service ``ncueeclass``: key ``account`` holds the student id, the id
holds the password); keyring is not a project dependency, run with ``uv run --with keyring``.

Safety: one attempt only (the school locks the account after 5 rejections), and when the account
is logged in elsewhere it answers "keep" (``act=keep``), never ``kick``.
"""

import httpx
from bs4 import BeautifulSoup

from eeclass_mcp.client.protocol import AuthenticationError

SERVICE = "ncueeclass"


class KeyringLoginProvider:
    """``AuthProvider`` that logs in once over HTTP and hands the cookies to the client."""

    def __init__(self, base_url: str) -> None:
        self._base_url = base_url.rstrip("/")
        self._attempted = False

    async def login(self) -> dict[str, str]:
        if self._attempted:
            raise AuthenticationError("The integration login runs once per test; not retrying")
        self._attempted = True

        import keyring  # only available through `uv run --with keyring`

        account = keyring.get_password(SERVICE, "account")
        password = account and keyring.get_password(SERVICE, account)
        if not password:
            raise AuthenticationError(f"No credentials in keyring service {SERVICE!r}")

        async with httpx.AsyncClient(
            base_url=self._base_url, timeout=30, follow_redirects=True
        ) as http:
            page = await http.get("/index/login")
            token = BeautifulSoup(page.text, "lxml").select_one("#login_form input[name=anticsrf]")
            if token is None:
                raise AuthenticationError("Login form not found; the login page may have changed")
            data = {
                "_fmSubmit": "yes",
                "formVer": "3.0",
                "formId": "login_form",
                "next": "/",
                "account": account,
                "password": password,
                "anticsrf": str(token["value"]),
            }
            for act in ("", "keep"):  # never "kick": that would log out the user's other devices
                data["act"] = act
                response = await http.post(
                    "/index/login", data=data, headers={"X-Requested-With": "XMLHttpRequest"}
                )
                if '"status":"false"' in response.text.replace(" ", ""):
                    # The response is not echoed: it could contain account details.
                    raise AuthenticationError("ee-class rejected the login; stopped, not retrying")
                if "checkMultiLogin" not in response.text:
                    break
            if "login_form" in (await http.get("/dashboard")).text:
                raise AuthenticationError("Still on the login page after logging in")
            return {cookie.name: cookie.value for cookie in http.cookies.jar}
