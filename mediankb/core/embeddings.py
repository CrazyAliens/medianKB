"""Embedding providers.

Only the hashing embedder is available offline. Real dense retrieval uses an
OpenAI-compatible ``/embeddings`` endpoint or a vendor-specific embedding API.
Provider errors always surface; retrieval never silently swaps in the hashing
baseline when a real model fails.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from typing import Protocol

from .tokenizer import tokenize
from .url_safety import UnsafeUrlError, urlopen_safe

KeyResolver = Callable[[str | None], str]


class EmbeddingError(RuntimeError):
    pass


class Embedder(Protocol):
    name: str

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class HashEmbedder:
    """Offline hashing baseline, not a semantic model.

    Each token is signed-hashed into a fixed vector and L2-normalized. It is
    useful for tests and a zero-network demo, but results must not be reported
    as neural dense retrieval.
    """

    def __init__(self, dim: int = 512) -> None:
        if dim < 16:
            raise ValueError("dim must be at least 16")
        self.dim = dim
        self.name = f"median-hash-{dim}@v1"

    def _embed(self, text: str) -> list[float]:
        vector = [0.0] * self.dim
        for token in tokenize(text):
            digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
            value = int.from_bytes(digest, "big")
            index = value % self.dim
            vector[index] += 1.0 if (value >> 63) == 0 else -1.0
        length = math.sqrt(math.fsum(value * value for value in vector))
        if length == 0:
            return vector
        return [value / length for value in vector]

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._embed(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)


def _post_json(
    url: str,
    payload: dict,
    headers: dict[str, str],
    timeout: float,
    *,
    label: str = "embedding",
) -> dict:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urlopen_safe(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise EmbeddingError(f"{label} endpoint returned HTTP {exc.code}: {detail}") from exc
    except UnsafeUrlError as exc:
        raise EmbeddingError(str(exc)) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        # Never echo the raw URL: it may carry a credential in its query string.
        raise EmbeddingError(f"cannot reach {label} endpoint: {exc}") from exc
    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        raise EmbeddingError(f"{label} endpoint returned non-JSON data") from exc
    if not isinstance(data, dict):
        raise EmbeddingError(f"{label} endpoint returned an unexpected payload")
    return data


class OpenAICompatibleEmbedder:
    """POST ``/embeddings`` using a secret read only from an env variable."""

    def __init__(
        self,
        model: str = "text-embedding-3-small",
        *,
        base_url: str = "https://api.openai.com/v1",
        api_key_env: str = "OPENAI_API_KEY",
        timeout: float = 60.0,
        batch_size: int = 32,
        key_resolver: KeyResolver | None = None,
    ) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.batch_size = batch_size
        self.api_key_env = api_key_env
        self.key_resolver = key_resolver
        self.name = f"openai-compatible:{model}@{self.base_url}"

    def _key(self) -> str:
        value = (
            self.key_resolver(self.api_key_env)
            if self.key_resolver is not None
            else os.environ.get(self.api_key_env, "").strip()
        )
        if not value:
            raise EmbeddingError(f"environment variable {self.api_key_env} is not set")
        return value

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._key()}"}

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        headers = self._headers()
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            batch = list(texts[start : start + self.batch_size])
            data = _post_json(
                f"{self.base_url}/embeddings",
                {"model": self.model, "input": batch},
                headers,
                self.timeout,
            )
            rows = sorted(data.get("data", []), key=lambda row: row.get("index", 0))
            if len(rows) != len(batch):
                raise EmbeddingError(f"expected {len(batch)} embeddings, received {len(rows)}")
            try:
                vectors.extend([float(value) for value in row["embedding"]] for row in rows)
            except (KeyError, TypeError, ValueError) as exc:
                raise EmbeddingError("embedding endpoint returned a malformed vector") from exc
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


class OpenAIMultimodalEmbedder:
    """Text-only use of a vendor's multimodal embedding endpoint.

    Alibaba ``*-vl-embedding`` / ``embedding-vision``, Tencent ``vl-embedding``
    and Volcengine ``doubao-embedding-vision-*`` accept a list of text parts
    rather than a plain string. One request per text keeps the wire format
    identical across all three vendors.
    """

    def __init__(
        self,
        model: str,
        *,
        base_url: str,
        api_key_env: str | None = None,
        timeout: float = 60.0,
        key_resolver: KeyResolver | None = None,
        path: str = "/embeddings",
    ) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key_env = api_key_env
        self.timeout = timeout
        self.key_resolver = key_resolver
        self.path = path if path.startswith("/") else "/" + path
        self.name = f"openai-multimodal:{model}@{self.base_url}"

    def _headers(self) -> dict[str, str]:
        key = (
            self.key_resolver(self.api_key_env)
            if self.key_resolver is not None
            else (os.environ.get(self.api_key_env, "").strip() if self.api_key_env else "")
        )
        if not key:
            raise EmbeddingError(f"environment variable {self.api_key_env} is not set")
        return {"Authorization": f"Bearer {key}"}

    def _one(self, text: str) -> list[float]:
        data = _post_json(
            f"{self.base_url}{self.path}",
            {
                "model": self.model,
                "input": [{"type": "text", "text": text}],
                "encoding_format": "float",
            },
            self._headers(),
            self.timeout,
        )
        rows = data.get("data")
        if not isinstance(rows, list) or not rows:
            raise EmbeddingError("embedding endpoint did not return a vector")
        try:
            return [float(value) for value in rows[0]["embedding"]]
        except (KeyError, TypeError, ValueError) as exc:
            raise EmbeddingError("embedding endpoint returned a malformed vector") from exc

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._one(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._one(text)


class GeminiEmbedder:
    """Google's native ``embedContent`` API (key sent in ``x-goog-api-key``)."""

    def __init__(
        self,
        model: str = "models/text-embedding-004",
        *,
        base_url: str = "https://generativelanguage.googleapis.com",
        api_key_env: str | None = "GEMINI_API_KEY",
        timeout: float = 60.0,
        key_resolver: KeyResolver | None = None,
    ) -> None:
        self.model = model[len("models/") :] if model.startswith("models/") else model
        self.base_url = base_url.rstrip("/")
        self.api_key_env = api_key_env
        self.timeout = timeout
        self.key_resolver = key_resolver
        self.name = f"gemini:{self.model}"

    def _url(self) -> str:
        return (
            f"{self.base_url}/v1beta/models/"
            f"{urllib.parse.quote(self.model, safe='')}:embedContent"
        )

    def _headers(self) -> dict[str, str]:
        key = (
            self.key_resolver(self.api_key_env)
            if self.key_resolver is not None
            else (os.environ.get(self.api_key_env, "").strip() if self.api_key_env else "")
        )
        return {"x-goog-api-key": key} if key else {}

    def _one(self, text: str) -> list[float]:
        data = _post_json(
            self._url(),
            {
                "model": f"models/{self.model}",
                "content": {"parts": [{"text": text}]},
            },
            self._headers(),
            self.timeout,
        )
        try:
            values = data["embedding"]["values"]
            return [float(value) for value in values]
        except (KeyError, TypeError, ValueError) as exc:
            raise EmbeddingError("Gemini returned a malformed embedding vector") from exc

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._one(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._one(text)


def _openai_embed_batch_limit(model: str | None) -> int:
    """Rows allowed in one ``/embeddings`` request for known vendors.

    DashScope text-embedding limits (docs, 2026-12): qwen3.7-text-embedding
    accepts up to 20 rows per request, text-embedding-v3/v4 10 rows and
    text-embedding-v1/v2 25 rows. Unknown models keep the generic limit.
    """
    name = (model or "").strip().lower()
    if name.startswith("qwen3.7-text-embedding"):
        return 20
    if name in {"text-embedding-v3", "text-embedding-v4"}:
        return 10
    if name in {"text-embedding-v1", "text-embedding-v2"}:
        return 25
    return 32


def create_embedder(
    kind: str = "hash",
    *,
    model: str | None = None,
    base_url: str | None = None,
    dim: int = 512,
    api_key_env: str = "OPENAI_API_KEY",
    timeout: float = 60.0,
    batch_size: int = 8,
    key_resolver: KeyResolver | None = None,
    multimodal_path: str = "/embeddings",
) -> Embedder:
    if kind == "hash":
        return HashEmbedder(dim)
    if kind == "openai":
        limit = _openai_embed_batch_limit(model)
        return OpenAICompatibleEmbedder(
            model or "text-embedding-3-small",
            base_url=base_url or "https://api.openai.com/v1",
            api_key_env=api_key_env,
            timeout=timeout,
            batch_size=min(batch_size, limit) if batch_size > 0 else limit,
            key_resolver=key_resolver,
        )
    if kind == "openai_multimodal":
        return OpenAIMultimodalEmbedder(
            model or "text-embedding-v3",
            base_url=base_url
            or "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1",
            api_key_env=api_key_env,
            timeout=timeout,
            key_resolver=key_resolver,
            path=multimodal_path,
        )
    if kind == "gemini":
        return GeminiEmbedder(
            model or "models/text-embedding-004",
            base_url=base_url or "https://generativelanguage.googleapis.com",
            api_key_env=api_key_env,
            timeout=timeout,
            key_resolver=key_resolver,
        )
    raise ValueError(f"unknown embedder kind: {kind}")
