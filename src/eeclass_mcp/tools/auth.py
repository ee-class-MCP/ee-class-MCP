import logging

from mcp.server.mcpserver import Context, MCPServer

from eeclass_mcp.app_context import get_app_context
from eeclass_mcp.models.auth import AuthStatus, LoginResult, LogoutResult

logger = logging.getLogger(__name__)

async def login(ctx: Context, username: str, password: str) -> LoginResult:
    """Log in to eeclass with the user's credentials.

    Call this tool when another tool returns a not-logged-in error, or when
    the user asks to log in or switch accounts. Ask the user for their
    username and password first; never guess or reuse credentials from
    elsewhere.

    Credentials are kept only in memory for the current process and are
    never written to disk.

    Args:
        username: The user's eeclass account (student ID). Leading and
            trailing whitespace is stripped.
        password: The user's eeclass password.

    Returns:
        LoginResult: ``success`` is True if login succeeded, False
        otherwise; ``username`` is the stripped account name; ``message``
        is a short status description.
    """
    try:
        await get_app_context(ctx).client.login(username, password)
        return LoginResult(success=True, username=username.strip(), message="Login successful.")
    except Exception as e:
        logger.error("Login failed for user %s: %s", username.strip(), type(e).__name__)
        return LoginResult(success=False, username = username.strip(), message="Login failed")

async def logout(ctx: Context) -> LogoutResult:
    """Log out of eeclass and end the current session.

    Call this tool when the user asks to log out, or before switching to a
    different account. After logging out, other tools will return a
    not-logged-in error until the login tool is called again.

    Returns:
        LogoutResult: ``success`` is True if the logout went through,
        False otherwise; ``message`` contains a short status description.
    """
    try:
        await get_app_context(ctx).client.logout()
        return LogoutResult(success=True, message="Logout successful")
    except Exception as e:
        logger.error("Logout failed: %s", type(e).__name__)
        return LogoutResult(success=False, message="Logout failed")

async def get_auth_status(ctx: Context) -> AuthStatus:
    """Check whether the server is currently logged in to eeclass.

    Call this tool to check the login state before other tools are used,
    or when the user asks whether they are logged in. If ``authenticated``
    is False, ask the user for their username and password and call the
    login tool.

    This tool does not log in or change the session; it only reports the
    current state.

    Returns:
        AuthStatus: ``authenticated`` is True if a valid session exists;
        ``username`` is the logged-in student ID, or None if not logged in;
         ``credential_source`` indicates where the current credentials came
        from (``"runtime"`` = given via the login tool, ``"env"`` = loaded
        from server config, ``"none"`` = no credentials).
    """
    try:
        return get_app_context(ctx).client.get_auth_status()
    except Exception as e:
        logger.error("Get Auth Status failed: %s", type(e).__name__)
        return AuthStatus(authenticated=False, credential_source="none")

def register(mcp: MCPServer) -> None:
    """Register authentication-related tools on the MCPServer."""
    mcp.tool()(login)
    mcp.tool()(logout)
    mcp.tool()(get_auth_status)