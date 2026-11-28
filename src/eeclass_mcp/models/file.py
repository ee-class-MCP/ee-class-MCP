"""Pydantic data model for file attachments."""

from pydantic import BaseModel, Field, HttpUrl


class Attachment(BaseModel):
    """Represents a downloadable file attachment."""

    id: str | None = Field(default=None, description="Attachment identifier if available.")
    filename: str = Field(..., description="Display name or filename of the attachment.")
    download_url: HttpUrl = Field(..., description="Absolute URL to download the file.")
    file_size: str | None = Field(default=None, description="Human-readable file size if shown.")
