"""Pydantic data models for authentication state and results."""

from typing import Literal

from pydantic import BaseModel


class AuthStatus(BaseModel):
    authenticated: bool
    username: str | None = None
    credential_source: Literal["runtime", "env", "none"] = "none"


class LoginResult(BaseModel):
    success: bool
    username: str
    message: str


class LogoutResult(BaseModel):
    success: bool
    message: str
