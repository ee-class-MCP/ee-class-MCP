"""Live login check. Run manually: uv run pytest -m integration tests/client"""

import pytest

from eeclass_mcp.client.auth import PlaywrightAuthProvider
from eeclass_mcp.client.http_client import HttpxEeClassClient
from eeclass_mcp.client.protocol import AuthenticationError
from eeclass_mcp.config import Settings


@pytest.mark.integration
async def test_live_login_dashboard_logout():
    settings = Settings()
    if not settings.username.strip() or not settings.password.get_secret_value():
        pytest.skip("EECLASS_USERNAME / EECLASS_PASSWORD are not configured")

    client = HttpxEeClassClient(settings, PlaywrightAuthProvider(settings))
    try:
        await client.login(settings.username, settings.password.get_secret_value())
        html = await client.get_html("/dashboard")
        # Compare outside the assert so a failure never prints page content or the student ID.
        logged_in = "login_form" not in html and "/course/" in html
        assert logged_in, "dashboard did not look like a logged-in page"
        status_ok = client.get_auth_status().authenticated
        assert status_ok, "client does not report an authenticated session"

        await client.logout()
        with pytest.raises(AuthenticationError):
            await client.get_html("/dashboard")
    finally:
        await client.close()
