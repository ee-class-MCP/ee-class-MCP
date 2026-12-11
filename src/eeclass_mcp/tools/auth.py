import logging

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from eeclass_mcp.app_context import get_app_context
from eeclass_mcp.client.protocol import AuthenticationError
from eeclass_mcp.models.auth import AuthStatus, LoginResult, LogoutResult

logger = logging.getLogger(__name__)


async def login(ctx: Context) -> LoginResult:
    """Log in (or re-log in) to eeclass using the credentials configured on the server.

    Call this tool when another tool returns a not-logged-in / session-expired
    error, or when the user asks to log in again. This tool takes no
    arguments: credentials are read from the server configuration (.env),
    never from the chat. Never ask the user for their student ID, password,
    or session cookies.

    Returns:
        LoginResult: ``success`` is True if login succeeded, False
        otherwise; ``username`` is the configured account name (empty if
        not configured); ``message`` is a short status description telling
        you what to tell the user.
    """
    app = get_app_context(ctx)
    username = app.settings.username.strip()
    password = app.settings.password.get_secret_value()

    if not username or not password:
        return LoginResult(
            success=False,
            username=username,
            message=(
                "Login failed: credentials are not configured on the server. "
                "Tell the user to set EECLASS_USERNAME and EECLASS_PASSWORD in the "
                ".env file, then restart the MCP server."
            ),
        )

    try:
        await app.client.login(username, password)
        return LoginResult(success=True, username=username, message="Login successful.")
    except AuthenticationError:
        logger.warning("Login rejected for user %s", username)
        return LoginResult(
            success=False,
            username=username,
            message=(
                "Login failed: the credentials in .env were rejected. Tell the user to "
                "check EECLASS_USERNAME and EECLASS_PASSWORD in .env, then restart the "
                "MCP server. Do not retry."
            ),
        )
    except Exception as e:
        logger.error("Login failed for user %s: %s", username, type(e).__name__)
        raise ToolError(
            "Login could not be completed due to a server/client error. "
            "Do not ask the user for credentials."
        ) from None


async def logout(ctx: Context) -> LogoutResult:
    """Log out of eeclass and end the current session.

    Call this tool when the user asks to log out. To use a different account,
    the user must change EECLASS_USERNAME / EECLASS_PASSWORD in .env and
    restart the MCP server; never ask for credentials in chat.

    Returns:
        LogoutResult: ``success`` is True if the logout went through,
        False otherwise; ``message`` contains a short status description.
    """

    app = get_app_context(ctx)

    try:
        await app.client.logout()
        return LogoutResult(success=True, message="Logout successful")
    except Exception as e:
        logger.error("Logout failed: %s", type(e).__name__)
        raise ToolError(
            "Logout could not be completed due to a server/client error; "
            "the session may still be active. Tell the user logout failed "
            "and do not ask for credentials."
        ) from None


async def get_auth_status(ctx: Context) -> AuthStatus:
    """Check whether the server is currently logged in to eeclass.

    Call this tool to check the login state before other tools are used,
    or when the user asks whether they are logged in. If ``authenticated``
    is False, call the login tool (it takes no arguments).
    If login also fails, relay its message to the user.
    Never ask the user for their password.

    This tool does not log in or change the session; it only reports the
    current state.

    Returns:
        AuthStatus: ``authenticated`` is True if a valid session exists;
        ``username`` is the logged-in student ID, or None if not logged in;
        ``credential_source`` indicates where the current credentials came
        from (``"env"`` = loaded from server config, ``"none"`` = no
        credentials). It is informational only; never ask the user for
        credentials based on it.
    """
    app = get_app_context(ctx)

    try:
        return app.client.get_auth_status()
    except Exception as e:
        logger.error("Get Auth Status failed: %s", type(e).__name__)
        raise ToolError(
            "Unable to get authentication status (system error). "
            "Do not ask the user for credentials."
        ) from None


def register(mcp: MCPServer) -> None:
    """Register authentication-related tools on the MCPServer."""
    mcp.tool()(login)
    mcp.tool()(logout)
    mcp.tool()(get_auth_status)
