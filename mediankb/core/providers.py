"""Declarative model-provider registry for medianKB.

medianKB only needs two model capabilities for RAG: chat completion (the
grounded answer) and text embeddings (the dense index). Most vendors expose
an OpenAI-compatible HTTP API, so one client covers them; Anthropic, Gemini
and Anthropic/Gemini have their own wire format and get a thin dedicated client.

Design rules:

* The registry is data, not subclasses. Adding a vendor is one ``ProviderInfo``
  entry, no code change.
* Only the standard library is used (``urllib``), matching the rest of the
  project; no vendor SDK is a hard dependency.
* Secrets are read from ``os.environ`` at call time. They are never stored in
  a dataclass, logged, returned by an endpoint, or embedded in a URL that is
  exposed to the client. Gemini's ``?key=`` lives only in the outbound URL.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

from .url_safety import UnsafeUrlError, urlopen_safe

CHAT_STYLES = ("openai", "anthropic", "gemini", "none")
EMBED_STYLES = ("openai", "openai_multimodal", "gemini", "builtin", "none")

KeyResolver = Callable[[str | None], str]

# Model categories shown in the model-configuration console (same order and
# labels as the Dify-style model type menu).
MODEL_CATEGORIES: dict[str, str] = {
    "llm": "大语言模型",
    "embedding": "向量模型",
    "rerank": "重排模型",
    "asr": "语音识别",
    "tts": "语音合成",
    "vision": "视觉模型",
    "image_generation": "图片生成",
    "image_to_video": "图生视频",
    "text_to_video": "文生视频",
}
# Only these two take part in medianKB's retrieval / chat runtime today.
RUNTIME_CATEGORIES = frozenset({"llm", "embedding"})

MULTIMODAL_EMBED_MARKERS = ("vl-embedding", "embedding-vision", "multimodal")
# Vendors whose multimodal embedding endpoint is /embeddings/multimodal.
MULTIMODAL_PATH_VENDORS = frozenset({"tencent", "volcanic"})


def wants_multimodal_embedding(model: str | None) -> bool:
    name = (model or "").lower()
    return any(marker in name for marker in MULTIMODAL_EMBED_MARKERS)


def embed_backend_for(provider: str, model: str | None) -> str:
    """Pick the concrete embedding backend from provider *and* model name.

    Providers that offer both plain and multimodal embeddings must not force
    every model through the multimodal payload: only ``vl-embedding`` /
    ``embedding-vision`` / ``multimodal`` models use it.
    """
    info = provider_info(provider)
    style = info.embed_style
    if style == "builtin":
        return "hash"
    if style == "openai_multimodal":
        chosen = model or info.default_embedding_model
        return "openai_multimodal" if wants_multimodal_embedding(chosen) else "openai"
    return style


def multimodal_embed_path(provider: str) -> str:
    return "/embeddings/multimodal" if provider in MULTIMODAL_PATH_VENDORS else "/embeddings"


class LLMError(RuntimeError):
    """A wire-level failure while calling a chat provider."""


@dataclass(frozen=True)
class ProviderInfo:
    """One declarative provider entry (no secrets, no client instances)."""

    provider: str
    name: str
    kind: str  # cloud | self-hosted | local | builtin | custom
    default_base_url: str | None
    api_key_env: str | None
    chat_style: str  # one of CHAT_STYLES
    embed_style: str  # one of EMBED_STYLES
    default_model: str | None = None
    default_embedding_model: str | None = None
    models: tuple[str, ...] = ()
    embedding_models: tuple[str, ...] = ()
    notes: str = ""


def _provider(
    provider: str,
    name: str,
    kind: str,
    base_url: str | None,
    api_key_env: str | None,
    chat_style: str,
    embed_style: str,
    default_model: str | None = None,
    default_embedding_model: str | None = None,
    models: tuple[str, ...] = (),
    embedding_models: tuple[str, ...] = (),
    notes: str = "",
) -> ProviderInfo:
    if chat_style not in CHAT_STYLES:
        raise ValueError(f"invalid chat style for {provider}: {chat_style}")
    if embed_style not in EMBED_STYLES:
        raise ValueError(f"invalid embed style for {provider}: {embed_style}")
    return ProviderInfo(
        provider=provider,
        name=name,
        kind=kind,
        default_base_url=base_url,
        api_key_env=api_key_env,
        chat_style=chat_style,
        embed_style=embed_style,
        default_model=default_model,
        default_embedding_model=default_embedding_model,
        models=models,
        embedding_models=embedding_models,
        notes=notes,
    )


PROVIDERS: dict[str, ProviderInfo] = {}


def _register(*entries: ProviderInfo) -> None:
    for entry in entries:
        PROVIDERS[entry.provider] = entry


_register(
    _provider(
        "openai", "OpenAI", "cloud", "https://api.openai.com/v1", "OPENAI_API_KEY",
        "openai", "openai", "gpt-4o-mini", "text-embedding-3-small",
        ("gpt-4o", "gpt-4o-mini", "gpt-3.5-turbo"),
        ("text-embedding-ada-002", "text-embedding-3-small", "text-embedding-3-large"),
    ),
    _provider(
        "deepseek", "DeepSeek", "cloud", "https://api.deepseek.com", "DEEPSEEK_API_KEY",
        "openai", "none", "deepseek-chat", None,
        ("deepseek-chat", "deepseek-reasoner"),
        notes="OpenAI-compatible; reasoning_content is ignored for grounded chat.",
    ),
    _provider(
        "kimi", "Moonshot Kimi", "cloud", "https://api.moonshot.cn/v1", "MOONSHOT_API_KEY",
        "openai", "none", "moonshot-v1-8k", None,
        ("moonshot-v1-8k", "moonshot-v1-32k", "moonshot-v1-128k"),
    ),
    _provider(
        "zhipu", "智谱 GLM", "cloud", "https://open.bigmodel.cn/api/paas/v4", "ZHIPU_API_KEY",
        "openai", "none", "glm-4", None,
        ("glm-4", "glm-4v", "glm-3-turbo", "glm-4v-plus", "glm-4v-flash"),
    ),
    _provider(
        "aliyun_bai_lian", "阿里云百炼", "cloud",
        "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1", "DASHSCOPE_API_KEY",
        "openai", "openai_multimodal", "qwen-plus", "qwen3.7-text-embedding",
        ("qwen-plus", "qwen-turbo", "qwen-max", "qwen3-plus"),
        (
            "qwen3.7-text-embedding",
            "qwen3.7-text-embedding-flash",
            "text-embedding-v4",
            "text-embedding-v3",
            "text-embedding-v2",
            "text-embedding-v1",
        ),
        notes=(
            "默认 API URL 是华北2（北京）的千问 OpenAI 兼容地址 cn-beijing.maas.qianwenaiapi.com"
            "（dashscope 共享域名自 2026-09-30 起进入维护）；建议在模型配置里换成自己的业务空间专属域名"
            " https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1。"
            "普通向量走标准 /embeddings；*-vl-embedding / embedding-vision 才走多模态输入。"
        ),
    ),
    _provider(
        "siliconcloud", "硅基流动", "cloud", "https://api.siliconflow.cn/v1", "SILICONFLOW_API_KEY",
        "openai", "openai", "Qwen/Qwen2.5-7B-Instruct", "BAAI/bge-m3",
        ("deepseek-ai/DeepSeek-V3", "Qwen/Qwen2.5-7B-Instruct", "THUDM/glm-4-9b-chat"),
        ("BAAI/bge-m3", "netease-youdao/bce-embedding-base_v1"),
    ),
    _provider(
        "minimax", "MiniMax", "cloud", "https://api.minimaxi.com/v1", "MINIMAX_API_KEY",
        "openai", "none", "MiniMax-M2.5", None,
        ("MiniMax-M2.5", "MiniMax-M1", "MiniMax-Text-01"),
    ),
    _provider(
        "volcanic", "火山方舟", "cloud", "https://ark.cn-beijing.volces.com/api/v3", "ARK_API_KEY",
        "openai", "openai_multimodal", "ep-xxxxxxxxxx-yyyy", None,
        ("ep-xxxxxxxxxx-yyyy", "doubao-seed-1-6"),
        (),
        notes="Use the Ark endpoint id as the model; doubao-embedding-vision-* uses multimodal input.",
    ),
    _provider(
        "tencent", "腾讯云 TokenHub", "cloud", "https://tokenhub.tencentmaas.com/v1", "TENCENT_API_KEY",
        "openai", "openai_multimodal", "deepseek-v3", "kinfra-text-embedding-0.6b",
        (),
        ("kinfra-text-embedding-0.6b", "kinfra-text-embedding-4b"),
        notes="vl-embedding models are embedded one text at a time with multimodal input.",
    ),
    _provider(
        "regolo", "Regolo", "cloud", "https://api.regolo.ai/v1", "REGOLO_API_KEY",
        "openai", "openai", "Phi-4", "gte-Qwen2",
        ("Phi-4", "Llama-3.3-70B-Instruct", "DeepSeek-R1-Distill-Qwen-32B"),
        ("gte-Qwen2",),
        notes="Default base URL can be overridden with MEDIANKB_LLM_BASE_URL.",
    ),
    _provider(
        "docker_ai", "Docker AI", "self-hosted", "http://localhost:12434/engines/v1", None,
        "openai", "openai", "ai/qwen3-vl:8B", "ai/qwen3-embedding-vllm",
        ("ai/qwen3-vl:8B",), ("ai/qwen3-embedding-vllm",),
        notes="Set the Docker Model Runner base URL explicitly for your host.",
    ),
    _provider(
        "vllm", "vLLM", "self-hosted", None, None,
        "openai", "openai", "Qwen/Qwen2.5-7B-Instruct", "BAAI/bge-m3",
        (), (),
        notes="MEDIANKB_LLM_BASE_URL is required; a trailing /v1 is used verbatim.",
    ),
    _provider(
        "xinference", "Xinference", "self-hosted", None, None,
        "openai", "openai", "qwen2.5-instruct", "bge-m3",
        (), (),
        notes="MEDIANKB_LLM_BASE_URL is required; point it at the /v1 endpoint.",
    ),
    _provider(
        "anthropic", "Anthropic Claude", "cloud", "https://api.anthropic.com", "ANTHROPIC_API_KEY",
        "anthropic", "none", "claude-3-5-sonnet-20241022", None,
        (
            "claude-3-opus-20240229", "claude-3-sonnet-20240229", "claude-3-haiku-20240307",
            "claude-3-5-sonnet-20240620", "claude-3-5-haiku-20241022", "claude-3-5-sonnet-20241022",
        ),
    ),
    _provider(
        "gemini", "Google Gemini", "cloud", "https://generativelanguage.googleapis.com", "GEMINI_API_KEY",
        "gemini", "gemini", "gemini-1.5-flash", "models/text-embedding-004",
        ("gemini-1.5-flash", "gemini-1.5-pro", "gemini-1.0-pro"),
        ("models/embedding-001", "models/text-embedding-004"),
        notes="Uses generateContent / embedContent with the key in the outbound URL only.",
    ),
    _provider(
        "custom", "Custom / OpenAI-compatible", "custom", None, "MEDIANKB_LLM_API_KEY",
        "openai", "openai", None, None,
        (), (),
        notes="Any self-hosted endpoint speaking the OpenAI protocol.",
    ),
    # Built-ins are listed so /api/providers is a complete capability catalogue.
    _provider(
        "hash", "Hashing baseline", "builtin", None, None,
        "none", "builtin", None, None, (), (),
        notes="Deterministic offline baseline; not a semantic model.",
    ),
)


def provider_info(provider: str) -> ProviderInfo:
    try:
        return PROVIDERS[provider]
    except KeyError as exc:
        raise ValueError(f"unknown provider: {provider}") from exc


def _api_key(api_key_env: str | None, key_resolver: KeyResolver | None = None) -> str:
    if key_resolver is not None:
        return key_resolver(api_key_env).strip()
    if not api_key_env:
        return ""
    return os.environ.get(api_key_env, "").strip()


def _post_json(
    url: str,
    payload: dict,
    headers: dict[str, str],
    timeout: float,
    *,
    label: str = "LLM",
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
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise LLMError(f"{label} 返回 HTTP {exc.code}：{detail}") from exc
    except UnsafeUrlError as exc:
        raise LLMError(str(exc)) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LLMError(f"无法连接 {label} 服务：{exc}") from exc
    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        raise LLMError(f"{label} 返回了无法解析的响应") from exc
    if not isinstance(data, dict):
        raise LLMError(f"{label} 返回了无法解析的响应")
    return data


def _require_text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise LLMError("LLM 返回了空回答")
    return value.strip()


class LLMClient(Protocol):
    provider: str
    model: str

    def chat(
        self,
        messages: Sequence[dict[str, str]],
        *,
        temperature: float = 0.2,
        timeout: float | None = None,
    ) -> str: ...


class OpenAICompatibleChat:
    """One client for every vendor speaking ``POST /chat/completions``."""

    def __init__(
        self,
        model: str,
        *,
        base_url: str,
        provider: str = "openai",
        api_key_env: str | None = None,
        timeout: float = 60.0,
        key_resolver: KeyResolver | None = None,
    ) -> None:
        self.provider = provider
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key_env = api_key_env
        self.timeout = timeout
        self.key_resolver = key_resolver

    def _headers(self) -> dict[str, str]:
        key = _api_key(self.api_key_env, self.key_resolver)
        return {"Authorization": f"Bearer {key}"} if key else {}

    def chat(
        self,
        messages: Sequence[dict[str, str]],
        *,
        temperature: float = 0.2,
        timeout: float | None = None,
    ) -> str:
        data = _post_json(
            f"{self.base_url}/chat/completions",
            {
                "model": self.model,
                "temperature": temperature,
                "messages": [dict(message) for message in messages],
            },
            self._headers(),
            timeout or self.timeout,
        )
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("LLM 返回了无法解析的响应") from exc
        return _require_text(content)


class AnthropicChat:
    """Native Messages API: ``x-api-key`` + ``anthropic-version`` headers."""

    def __init__(
        self,
        model: str,
        *,
        base_url: str = "https://api.anthropic.com",
        api_key_env: str | None = "ANTHROPIC_API_KEY",
        timeout: float = 60.0,
        key_resolver: KeyResolver | None = None,
    ) -> None:
        self.provider = "anthropic"
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key_env = api_key_env
        self.timeout = timeout
        self.key_resolver = key_resolver

    def chat(
        self,
        messages: Sequence[dict[str, str]],
        *,
        temperature: float = 0.2,
        timeout: float | None = None,
    ) -> str:
        system = "\n\n".join(
            message["content"] for message in messages if message.get("role") == "system"
        )
        chat_messages = [
            {"role": message["role"], "content": message["content"]}
            for message in messages
            if message.get("role") != "system"
        ]
        payload: dict = {
            "model": self.model,
            "max_tokens": 1024,
            "temperature": temperature,
            "messages": chat_messages,
        }
        if system:
            payload["system"] = system
        data = _post_json(
            f"{self.base_url}/v1/messages",
            payload,
            {
                "x-api-key": _api_key(self.api_key_env, self.key_resolver),
                "anthropic-version": "2023-06-01",
            },
            timeout or self.timeout,
        )
        blocks = data.get("content")
        if not isinstance(blocks, list):
            raise LLMError("LLM 返回了无法解析的响应")
        content = "".join(
            block.get("text", "")
            for block in blocks
            if isinstance(block, dict) and isinstance(block.get("text", ""), str)
        )
        return _require_text(content)


class GeminiChat:
    """Native ``generateContent`` API using the ``x-goog-api-key`` header."""

    def __init__(
        self,
        model: str,
        *,
        base_url: str = "https://generativelanguage.googleapis.com",
        api_key_env: str | None = "GEMINI_API_KEY",
        timeout: float = 60.0,
        key_resolver: KeyResolver | None = None,
    ) -> None:
        self.provider = "gemini"
        self.model = model[len("models/") :] if model.startswith("models/") else model
        self.base_url = base_url.rstrip("/")
        self.api_key_env = api_key_env
        self.timeout = timeout
        self.key_resolver = key_resolver

    def _url(self, action: str) -> str:
        return (
            f"{self.base_url}/v1beta/models/"
            f"{urllib.parse.quote(self.model, safe='')}:{action}"
        )

    def chat(
        self,
        messages: Sequence[dict[str, str]],
        *,
        temperature: float = 0.2,
        timeout: float | None = None,
    ) -> str:
        system = "\n\n".join(
            message["content"] for message in messages if message.get("role") == "system"
        )
        contents = [
            {
                "role": "model" if message.get("role") == "assistant" else "user",
                "parts": [{"text": message["content"]}],
            }
            for message in messages
            if message.get("role") != "system"
        ]
        payload: dict = {
            "contents": contents,
            "generationConfig": {"temperature": temperature},
        }
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        headers: dict[str, str] = {}
        key = _api_key(self.api_key_env, self.key_resolver)
        if key:
            headers["x-goog-api-key"] = key
        data = _post_json(self._url("generateContent"), payload, headers, timeout or self.timeout)
        try:
            parts = data["candidates"][0]["content"]["parts"]
            content = "".join(part.get("text", "") for part in parts if isinstance(part, dict))
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("LLM 返回了无法解析的响应") from exc
        return _require_text(content)


def create_llm(
    provider: str,
    *,
    model: str,
    base_url: str | None = None,
    api_key_env: str | None = None,
    timeout: float = 60.0,
    key_resolver: KeyResolver | None = None,
) -> LLMClient:
    """Build a chat client from a registry id, raising on unusable configs."""
    info = provider_info(provider)
    if info.chat_style == "none":
        raise ValueError(f"provider {provider} does not provide a chat model")
    resolved_base = (base_url or info.default_base_url or "").rstrip("/")
    if not resolved_base:
        raise ValueError(f"provider {provider} requires an explicit base URL")
    if not (model or "").strip():
        raise ValueError(f"provider {provider} requires a model name")
    env = api_key_env if api_key_env is not None else info.api_key_env
    if info.chat_style == "openai":
        return OpenAICompatibleChat(
            model, base_url=resolved_base, provider=provider, api_key_env=env, timeout=timeout,
            key_resolver=key_resolver,
        )
    if info.chat_style == "anthropic":
        return AnthropicChat(model, base_url=resolved_base, api_key_env=env, timeout=timeout, key_resolver=key_resolver)
    if info.chat_style == "gemini":
        return GeminiChat(model, base_url=resolved_base, api_key_env=env, timeout=timeout, key_resolver=key_resolver)
    raise ValueError(f"unsupported chat style: {info.chat_style}")


def embed_style_for(provider: str) -> str:
    """Map a provider id to an ``create_embedder`` backend kind."""
    return provider_info(provider).embed_style


def public_provider(info: ProviderInfo, *, key_is_set: bool) -> dict:
    """Safe public view: no secret value, only whether its env var is set."""
    return {
        "provider": info.provider,
        "name": info.name,
        "kind": info.kind,
        "default_base_url": info.default_base_url,
        "api_key_env": info.api_key_env,
        "api_key_set": key_is_set,
        "chat_style": info.chat_style,
        "embed_style": info.embed_style,
        "default_model": info.default_model,
        "default_embedding_model": info.default_embedding_model,
        "models": list(info.models),
        "embedding_models": list(info.embedding_models),
        "notes": info.notes,
    }
