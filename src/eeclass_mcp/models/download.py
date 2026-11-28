"""Pydantic data model for locally downloaded files."""

from pydantic import BaseModel, Field, HttpUrl


class DownloadedFile(BaseModel):
    """Metadata returned after downloading an attachment locally."""

    filename: str = Field(..., description="Name of the downloaded file.")
    saved_path: str = Field(..., description="Absolute local path to the downloaded file.")
    size_bytes: int = Field(..., ge=0, description="File size in bytes.")
    content_type: str | None = Field(default=None, description="HTTP Content-Type header.")
    source_url: HttpUrl = Field(..., description="URL the file was downloaded from.")
