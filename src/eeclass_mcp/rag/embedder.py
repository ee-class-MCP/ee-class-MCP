"""Sentence Transformers embedder implementation tailored for EmbeddingGemma 2."""

import logging
import os
from collections.abc import Sequence
from typing import Any

from .protocol import RagDependencyError

logger = logging.getLogger(__name__)

QUERY_PROMPT_NAME = "SearchQuery"
DOCUMENT_PROMPT_NAME = "Document"


class SentenceTransformerEmbedder:
    """Lazy-loaded local embedder using ``sentence-transformers``.

    For ``google/embeddinggemma-2``:
    - ``text_only=False`` (default): enables text + vision encoders while disabling
      the audio encoder to keep VRAM compact (~920 MB in bf16 on GPU).
    - ``text_only=True``: disables both vision and audio encoders (~270M text backbone).
    Vectors are truncated via Matryoshka Representation Learning (MRL) to ``dimensions``
    and L2-normalized.
    """

    def __init__(
        self,
        model_id: str = "google/embeddinggemma-2",
        *,
        dimensions: int = 512,
        text_only: bool = False,
        device: str = "auto",
        batch_size: int = 16,
    ) -> None:
        self._model_id = model_id
        self._dimensions = dimensions
        self._text_only = text_only
        self._device = device
        self._batch_size = batch_size
        self._model: Any | None = None

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def _resolve_device(self, torch_module: Any) -> str:
        if self._device != "auto":
            return self._device
        if torch_module.cuda.is_available():
            return "cuda"
        mps = getattr(torch_module.backends, "mps", None)
        if mps is not None and mps.is_available():
            return "mps"
        return "cpu"

    def _ensure_model(self) -> Any:
        if self._model is not None:
            return self._model

        # Keep Hugging Face / tqdm download bars off stdout so MCP stdio framing stays intact.
        os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
        os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

        try:
            import torch
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:
            raise RagDependencyError(
                "Optional RAG dependencies are not installed. "
                "Install CPU with `uv sync --extra rag` "
                "or NVIDIA CUDA with `uv sync --extra rag-cuda`."
            ) from exc

        device = self._resolve_device(torch)
        dtype = (
            torch.bfloat16 if device == "cuda" and torch.cuda.is_bf16_supported() else torch.float32
        )

        init_kwargs: dict[str, Any] = {
            "device": device,
            "model_kwargs": {"torch_dtype": dtype},
        }
        if "embeddinggemma-2" in self._model_id.lower():
            if self._text_only:
                init_kwargs["config_kwargs"] = {
                    "vision_config": None,
                    "audio_config": None,
                }
            else:
                init_kwargs["config_kwargs"] = {
                    "audio_config": None,
                }

        logger.info(
            "Loading embedding model '%s' (device=%s, dimensions=%d, text_only=%s).",
            self._model_id,
            device,
            self._dimensions,
            self._text_only,
        )
        self._model = SentenceTransformer(self._model_id, **init_kwargs)
        return self._model

    def _encode(self, texts: Sequence[str], *, prompt_name: str) -> list[list[float]]:
        if not texts:
            return []
        model = self._ensure_model()
        encode_kwargs: dict[str, Any] = {
            "batch_size": self._batch_size,
            "truncate_dim": self._dimensions,
            "normalize_embeddings": True,
            "show_progress_bar": False,
            "convert_to_numpy": True,
        }
        prompts = getattr(model, "prompts", None) or {}
        if prompt_name in prompts:
            encode_kwargs["prompt_name"] = prompt_name
        else:
            logger.debug(
                "Model '%s' has no prompt named '%s'; encoding without prompt_name.",
                self._model_id,
                prompt_name,
            )

        vectors = model.encode(list(texts), **encode_kwargs)
        return [row.tolist() for row in vectors]

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return self._encode(texts, prompt_name=DOCUMENT_PROMPT_NAME)

    def embed_query(self, query: str) -> list[float]:
        return self._encode([query], prompt_name=QUERY_PROMPT_NAME)[0]

    def embed_images(self, images: Sequence[Any]) -> list[list[float]]:
        if not images:
            return []
        if self._text_only:
            raise RuntimeError(
                "Cannot embed images while EECLASS_EMBED_TEXT_ONLY=true. "
                "Set EECLASS_EMBED_TEXT_ONLY=false to enable the vision encoder."
            )
        model = self._ensure_model()
        vectors = model.encode(
            list(images),
            batch_size=min(self._batch_size, 4),
            truncate_dim=self._dimensions,
            normalize_embeddings=True,
            show_progress_bar=False,
            convert_to_numpy=True,
        )
        return [row.tolist() for row in vectors]
