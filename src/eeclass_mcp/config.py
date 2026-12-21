"""Application configuration loaded from environment variables or .env file."""

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for eeclass-mcp."""

    model_config = SettingsConfigDict(
        env_prefix="EECLASS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    base_url: str = Field(
        default="https://ncueeclass.ncu.edu.tw",
        description="Base URL of the NCU ee-class server.",
    )
    username: str = Field(
        default="",
        description="ee-class account username / student ID.",
    )
    password: SecretStr = Field(
        default=SecretStr(""),
        description="ee-class account password.",
    )
    download_dir: Path = Field(
        default=Path("downloads"),
        description="Local directory where downloaded attachments are saved.",
    )
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = Field(
        default="INFO",
        description="Logging level written to stderr.",
    )
    headless: bool = Field(
        default=True,
        description="Whether Playwright launches Chromium in headless mode.",
    )
    request_timeout: float = Field(
        default=30.0,
        gt=0,
        description="HTTP request timeout in seconds.",
    )
    rag_enabled: bool = Field(
        default=True,
        description="Enable local RAG indexing and semantic search tools.",
    )
    rag_db_path: Path = Field(
        default=Path("data/rag_db"),
        description="Local directory for the persistent ChromaDB vector store.",
    )
    embed_model: str = Field(
        default="google/embeddinggemma-2",
        description="Hugging Face model ID or local path for Sentence Transformers.",
    )
    embed_dimensions: Literal[128, 256, 512, 768] = Field(
        default=512,
        description="MRL output embedding dimension (truncate_dim).",
    )
    embed_text_only: bool = Field(
        default=False,
        description="Disable vision/audio encoders to load only the text backbone (~270M).",
    )
    embed_device: str = Field(
        default="auto",
        description="Inference device for Sentence Transformers ('auto', 'cpu', 'cuda', 'mps').",
    )
    rag_chunk_size: int = Field(
        default=800,
        gt=0,
        description="Target maximum character length per text chunk.",
    )
    rag_chunk_overlap: int = Field(
        default=120,
        ge=0,
        description="Character overlap between consecutive chunks of the same document.",
    )
    rag_max_file_size_mb: float = Field(
        default=25.0,
        gt=0,
        description="Maximum size (in MiB) of a single attachment allowed for RAG indexing.",
    )
    rag_save_downloads: bool | None = Field(
        default=None,
        description=(
            "Default policy for keeping downloaded attachments when indexing "
            "(True=keep in EECLASS_DOWNLOAD_DIR, False=delete temp file after indexing, "
            "None=require explicit save_downloads choice per call)."
        ),
    )
