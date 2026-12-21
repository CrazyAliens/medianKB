"""Provider registry tests: wire formats, config resolution and key hygiene.

Run from the project root:

    python -m unittest discover -s tests -v

A throw-away ThreadingHTTPServer records every outbound request, so no real
vendor account or network access is needed.
"""

from __future__ import annotations

import contextlib
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from mediankb import create_app
from mediankb.config import Settings
from mediankb.core.embeddings import GeminiEmbedder, OpenAIMultimodalEmbedder, create_embedder
from mediankb.core.providers import (
    CHAT_STYLES,
    EMBED_STYLES,
    PROVIDERS,
    AnthropicChat,
    GeminiChat,
    LLMError,
    OpenAICompatibleChat,
    create_llm,
    provider_info,
)
from mediankb.schemas import normalize_mode

WS = "/api/workspace/default"


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            body = {}
        self.server.calls.append(  # type: ignore[attr-defined]
            {"path": self.path, "headers": dict(self.headers), "body": body}
        )
        status, payload = self.server.responder(self.path, body)  # type: ignore[attr-defined]
        data = json.dumps(payload).encode("utf-8") if not isinstance(payload, bytes) else payload
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_args) -> None:
        pass


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, responder):
        self.calls: list[dict] = []
        self.responder = responder
        super().__init__(("127.0.0.1", 0), _Handler)


@contextlib.contextmanager
def fake_server(responder):
    server = _Server(responder)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def base_url(server: _Server, suffix: str = "") -> str:
    return f"http://127.0.0.1:{server.server_port}{suffix}"


def header(call: dict, name: str) -> str | None:
    """BaseHTTPRequestHandler title-cases header names."""
    return {key.lower(): value for key, value in call["headers"].items()}.get(name.lower())


OPENAI_REPLY = {"choices": [{"message": {"content": "OpenAI 回答"}}]}
ANTHROPIC_REPLY = {"content": [{"type": "text", "text": "Claude 回答"}]}
GEMINI_REPLY = {"candidates": [{"content": {"parts": [{"text": "Gemini 回答"}]}}]}

MESSAGES = [
    {"role": "system", "content": "只依据资料作答"},
    {"role": "user", "content": "年假有几天？"},
]


class RegistryTests(unittest.TestCase):
    def test_registry_has_expected_vendors(self):
        for key in (
            "openai", "deepseek", "kimi", "zhipu", "aliyun_bai_lian", "siliconcloud",
            "minimax", "volcanic", "tencent", "regolo", "docker_ai", "vllm",
            "xinference", "anthropic", "gemini", "custom", "hash",
        ):
            self.assertIn(key, PROVIDERS)
        self.assertEqual(len(PROVIDERS), 17)

    def test_registry_styles_are_valid(self):
        for info in PROVIDERS.values():
            self.assertIn(info.chat_style, CHAT_STYLES)
            self.assertIn(info.embed_style, EMBED_STYLES)
            self.assertEqual(info.provider, PROVIDERS[info.provider].provider)

    def test_registry_has_no_inline_secrets(self):
        for info in PROVIDERS.values():
            if info.default_base_url:
                self.assertTrue(info.default_base_url.startswith(("http://", "https://")))
            if info.api_key_env:
                self.assertTrue(info.api_key_env.isupper())

    def test_provider_info_unknown_raises(self):
        with self.assertRaisesRegex(ValueError, "unknown provider"):
            provider_info("not-a-vendor")

    def test_create_llm_unknown_raises(self):
        with self.assertRaises(ValueError):
            create_llm("not-a-vendor", model="x", base_url="http://127.0.0.1:1")

    def test_create_llm_rejects_embed_only_provider(self):
        with self.assertRaisesRegex(ValueError, "does not provide a chat model"):
            create_llm("hash", model="x", base_url="http://127.0.0.1:1")

    def test_create_llm_requires_base_url_for_custom(self):
        with self.assertRaisesRegex(ValueError, "requires an explicit base URL"):
            create_llm("custom", model="x")

    def test_create_llm_returns_right_client(self):
        cases = {
            "openai": OpenAICompatibleChat,
            "deepseek": OpenAICompatibleChat,
            "anthropic": AnthropicChat,
            "gemini": GeminiChat,
        }
        for provider, cls in cases.items():
            client = create_llm(provider, model="demo")
            self.assertIsInstance(client, cls)
            self.assertEqual(client.provider, provider)
            self.assertEqual(client.model, "demo")


class ChatClientTests(unittest.TestCase):
    def test_openai_compatible_request(self):
        with fake_server(lambda _p, _b: (200, OPENAI_REPLY)) as server:
            with mock.patch.dict("os.environ", {"TEST_LLM_KEY": "sk-secret"}):
                client = OpenAICompatibleChat(
                    "demo-llm", base_url=base_url(server, "/v1"), api_key_env="TEST_LLM_KEY"
                )
                answer = client.chat(MESSAGES)
        self.assertEqual(answer, "OpenAI 回答")
        call = server.calls[0]
        self.assertEqual(call["path"], "/v1/chat/completions")
        self.assertEqual(call["headers"]["Authorization"], "Bearer sk-secret")
        self.assertEqual(call["body"]["model"], "demo-llm")
        self.assertEqual(call["body"]["messages"], MESSAGES)
        self.assertEqual(call["body"]["temperature"], 0.2)

    def test_openai_compatible_without_key_sends_no_auth(self):
        with fake_server(lambda _p, _b: (200, OPENAI_REPLY)) as server:
            client = OpenAICompatibleChat("demo-llm", base_url=base_url(server, "/v1"))
            client.chat(MESSAGES)
        self.assertNotIn("Authorization", server.calls[0]["headers"])

    def test_openai_compatible_http_error(self):
        with fake_server(lambda _p, _b: (500, {"detail": "boom"})) as server:
            client = OpenAICompatibleChat("demo-llm", base_url=base_url(server))
            with self.assertRaisesRegex(LLMError, "LLM 返回 HTTP 500"):
                client.chat(MESSAGES)

    def test_openai_compatible_bad_json(self):
        with fake_server(lambda _p, _b: (200, b"not-json")) as server:
            client = OpenAICompatibleChat("demo-llm", base_url=base_url(server))
            with self.assertRaisesRegex(LLMError, "无法解析"):
                client.chat(MESSAGES)

    def test_openai_compatible_empty_answer(self):
        with fake_server(lambda _p, _b: (200, {"choices": [{"message": {"content": "  "}}]})) as server:
            client = OpenAICompatibleChat("demo-llm", base_url=base_url(server))
            with self.assertRaisesRegex(LLMError, "空回答"):
                client.chat(MESSAGES)

    def test_anthropic_request_shape(self):
        with fake_server(lambda _p, _b: (200, ANTHROPIC_REPLY)) as server:
            with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "ant-secret"}):
                client = create_llm("anthropic", model="claude-3-5-haiku-20241022")
                # Redirect only the base URL; the registry still supplies the key env.
                client.base_url = base_url(server)
                answer = client.chat(MESSAGES)
        self.assertEqual(answer, "Claude 回答")
        call = server.calls[0]
        self.assertEqual(call["path"], "/v1/messages")
        self.assertEqual(header(call, "x-api-key"), "ant-secret")
        self.assertEqual(header(call, "anthropic-version"), "2023-06-01")
        self.assertEqual(call["body"]["system"], "只依据资料作答")
        self.assertEqual(call["body"]["messages"], [MESSAGES[1]])
        self.assertEqual(call["body"]["max_tokens"], 1024)

    def test_gemini_request_shape(self):
        with fake_server(lambda _p, _b: (200, GEMINI_REPLY)) as server:
            with mock.patch.dict("os.environ", {"GEMINI_API_KEY": "gem-secret"}):
                client = create_llm("gemini", model="models/gemini-1.5-flash")
                client.base_url = base_url(server)
                answer = client.chat(MESSAGES)
        self.assertEqual(answer, "Gemini 回答")
        call = server.calls[0]
        self.assertTrue(call["path"].startswith("/v1beta/models/gemini-1.5-flash:generateContent"))
        self.assertNotIn("key=", call["path"])
        self.assertEqual(header(call, "x-goog-api-key"), "gem-secret")
        self.assertEqual(call["body"]["systemInstruction"]["parts"][0]["text"], "只依据资料作答")
        self.assertEqual(call["body"]["contents"][0]["role"], "user")

    def test_gemini_bad_response(self):
        with fake_server(lambda _p, _b: (200, {"candidates": []})) as server:
            client = GeminiChat("gemini-1.5-flash", base_url=base_url(server), api_key_env=None)
            with self.assertRaisesRegex(LLMError, "无法解析|空回答"):
                client.chat(MESSAGES)


class SettingsResolutionTests(unittest.TestCase):
    def test_legacy_pairing_still_required(self):
        with self.assertRaises(ValueError):
            Settings(db_path=Path(":memory:"), llm_base_url="http://127.0.0.1:1/v1")
        with self.assertRaises(ValueError):
            Settings(db_path=Path(":memory:"), llm_model="demo")

    def test_provider_defaults_are_folded_in(self):
        settings = Settings(db_path=Path(":memory:"), llm_provider="deepseek")
        spec = settings.resolved_llm
        self.assertEqual(spec["provider"], "deepseek")
        self.assertEqual(spec["model"], "deepseek-chat")
        self.assertEqual(spec["base_url"], "https://api.deepseek.com")
        self.assertEqual(spec["api_key_env"], "DEEPSEEK_API_KEY")
        self.assertTrue(settings.llm_configured)

    def test_model_only_with_provider_is_allowed(self):
        settings = Settings(db_path=Path(":memory:"), llm_provider="kimi", llm_model="moonshot-v1-32k")
        self.assertEqual(settings.resolved_llm["model"], "moonshot-v1-32k")

    def test_explicit_llm_api_key_env_overrides_provider_default(self):
        settings = Settings(
            db_path=Path(":memory:"), llm_provider="deepseek", llm_api_key_env="MY_KEY"
        )
        self.assertEqual(settings.resolved_llm["api_key_env"], "MY_KEY")

    def test_unknown_providers_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "unknown LLM provider"):
            Settings(db_path=Path(":memory:"), llm_provider="nope")
        with self.assertRaisesRegex(ValueError, "unknown embedding provider"):
            Settings(db_path=Path(":memory:"), embed_provider="nope")
        with self.assertRaisesRegex(ValueError, "does not provide an embedding model"):
            Settings(db_path=Path(":memory:"), embed_provider="deepseek")

    def test_embed_provider_resolution(self):
        settings = Settings(db_path=Path(":memory:"), embed_provider="siliconcloud")
        spec = settings.resolved_embedder
        self.assertEqual(spec["kind"], "openai")
        self.assertEqual(spec["model"], "BAAI/bge-m3")
        self.assertEqual(spec["base_url"], "https://api.siliconflow.cn/v1")
        self.assertEqual(spec["api_key_env"], "SILICONFLOW_API_KEY")

    def test_embed_provider_override(self):
        settings = Settings(
            db_path=Path(":memory:"),
            embed_provider="openai",
            embedding_model="text-embedding-3-large",
            embed_base_url="http://127.0.0.1:9/v1",
            embed_api_key_env="MY_EMBED_KEY",
        )
        spec = settings.resolved_embedder
        self.assertEqual(spec["model"], "text-embedding-3-large")
        self.assertEqual(spec["base_url"], "http://127.0.0.1:9/v1")
        self.assertEqual(spec["api_key_env"], "MY_EMBED_KEY")

    def test_from_env_reads_provider_variables(self):
        env = {
            "MEDIANKB_LLM_PROVIDER": "zhipu",
            "MEDIANKB_EMBED_PROVIDER": "aliyun_bai_lian",
            "MEDIANKB_EMBEDDING_MODEL": "text-embedding-v3",
        }
        with mock.patch.dict("os.environ", env, clear=False):
            settings = Settings.from_env()
        self.assertEqual(settings.llm_provider, "zhipu")
        self.assertEqual(settings.resolved_llm["model"], "glm-4")
        self.assertEqual(settings.embed_provider, "aliyun_bai_lian")
        # text-embedding-v3 is a plain embedding model: standard OpenAI payload.
        self.assertEqual(settings.resolved_embedder["kind"], "openai")

    def test_embed_backend_depends_on_model_name(self):
        cases = [
            ("aliyun_bai_lian", "text-embedding-v3", "openai", "/embeddings"),
            ("aliyun_bai_lian", "qwen-vl-embedding", "openai_multimodal", "/embeddings"),
            ("tencent", "kinfra-text-embedding-0.6b", "openai", "/embeddings"),
            ("tencent", "Tencent-vl-embedding-2", "openai_multimodal", "/embeddings/multimodal"),
            ("volcanic", "doubao-embedding-vision-250328", "openai_multimodal", "/embeddings/multimodal"),
            ("siliconcloud", "BAAI/bge-m3", "openai", "/embeddings"),
        ]
        for provider, model, kind, path in cases:
            with self.subTest(provider=provider, model=model):
                settings = Settings(
                    db_path=Path(":memory:"), embed_provider=provider, embedding_model=model
                )
                spec = settings.resolved_embedder
                self.assertEqual(spec["kind"], kind)
                self.assertEqual(spec["multimodal_path"], path)

    def test_normalize_mode_unaffected(self):
        self.assertEqual(normalize_mode("hybrid"), "blend")


class EmbedStyleTests(unittest.TestCase):
    def test_multimodal_embedding_request_shape(self):
        def responder(_path, body):
            return (200, {"data": [{"index": 0, "embedding": [0.1, 0.2]}]})

        with fake_server(responder) as server:
            with mock.patch.dict("os.environ", {"TEST_EMBED_KEY": "embed-secret"}):
                embedder = OpenAIMultimodalEmbedder(
                    "vl-embedding", base_url=base_url(server), api_key_env="TEST_EMBED_KEY"
                )
                vector = embedder.embed_query("年假政策")
        self.assertEqual(vector, [0.1, 0.2])
        call = server.calls[0]
        self.assertEqual(call["path"], "/embeddings")
        self.assertEqual(call["body"]["input"], [{"type": "text", "text": "年假政策"}])
        self.assertEqual(call["headers"]["Authorization"], "Bearer embed-secret")

    def test_gemini_embedding_request_shape(self):
        def responder(_path, body):
            return (200, {"embedding": {"values": [0.3, 0.4]}})

        with fake_server(responder) as server:
            with mock.patch.dict("os.environ", {"GEMINI_API_KEY": "gem-secret"}):
                embedder = GeminiEmbedder(
                    "models/text-embedding-004", base_url=base_url(server)
                )
                vectors = embedder.embed_documents(["一", "二"])
        self.assertEqual(vectors, [[0.3, 0.4], [0.3, 0.4]])
        self.assertEqual(len(server.calls), 2)
        self.assertNotIn("key=", server.calls[0]["path"])
        self.assertEqual(header(server.calls[0], "x-goog-api-key"), "gem-secret")
        self.assertEqual(
            server.calls[0]["body"]["content"]["parts"][0]["text"], "一"
        )

    def test_create_embedder_supports_new_kinds(self):
        self.assertIsInstance(
            create_embedder("openai_multimodal", model="vl-embedding", base_url="http://127.0.0.1:1"),
            OpenAIMultimodalEmbedder,
        )
        self.assertIsInstance(
            create_embedder("gemini", model="models/text-embedding-004", base_url="http://127.0.0.1:1"),
            GeminiEmbedder,
        )
        with self.assertRaisesRegex(ValueError, "unknown embedder kind"):
            create_embedder("not-a-kind")

    def test_qwen37_embedding_model_and_new_domain(self):
        info = provider_info("aliyun_bai_lian")
        self.assertEqual(
            info.default_base_url,
            "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1",
        )
        self.assertEqual(info.default_embedding_model, "qwen3.7-text-embedding")
        for name in (
            "qwen3.7-text-embedding",
            "qwen3.7-text-embedding-flash",
            "text-embedding-v4",
        ):
            self.assertIn(name, info.embedding_models)

        def responder(_path, body):
            rows = [
                {"index": i, "embedding": [0.1, 0.2]}
                for i, _ in enumerate(body.get("input") or [])
            ]
            return (200, {"data": rows})

        with fake_server(responder) as server:
            embedder = create_embedder(
                "openai",
                model="qwen3.7-text-embedding",
                base_url=base_url(server, "/compatible-mode/v1"),
                key_resolver=lambda _env: "qwen-secret",
                batch_size=64,
            )
            vectors = embedder.embed_documents([f"段落{i}" for i in range(45)])
        self.assertEqual(len(vectors), 45)
        # 45 texts at the qwen3.7 row limit of 20 -> 20 + 20 + 5.
        self.assertEqual([len(call["body"]["input"]) for call in server.calls], [20, 20, 5])
        self.assertEqual(server.calls[0]["path"], "/compatible-mode/v1/embeddings")
        self.assertEqual(server.calls[0]["body"]["model"], "qwen3.7-text-embedding")
        self.assertEqual(header(server.calls[0], "Authorization"), "Bearer qwen-secret")

    def test_remote_embedding_batch_limits(self):
        cases = {
            "qwen3.7-text-embedding-flash": 20,
            "text-embedding-v4": 10,
            "text-embedding-v3": 10,
            "text-embedding-v2": 25,
            "text-embedding-v1": 25,
            "some-other-model": 32,
        }
        for model, expected in cases.items():
            with self.subTest(model=model):
                embedder = create_embedder(
                    "openai", model=model, base_url="http://127.0.0.1:1", batch_size=64
                )
                self.assertEqual(embedder.batch_size, expected)


class ApiProviderTests(unittest.TestCase):
    def _app(self, **overrides):
        params = {
            "db_path": Path(":memory:"),
            "embedder_kind": "hash",
            "hash_dim": 128,
            "seed_demo": False,
        }
        params.update(overrides)
        return create_app(Settings(**params))

    def test_providers_endpoint_hides_secrets(self):
        app = self._app()
        with mock.patch.dict("os.environ", {"DEEPSEEK_API_KEY": "super-secret-value"}):
            with TestClient(app) as client:
                response = client.get("/api/providers")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertGreaterEqual(data["total"], 17)
        by_id = {item["provider"]: item for item in data["items"]}
        self.assertTrue(by_id["deepseek"]["api_key_set"])
        self.assertFalse(by_id["kimi"]["api_key_set"])
        self.assertNotIn("super-secret-value", response.text)
        self.assertEqual(by_id["deepseek"]["api_key_env"], "DEEPSEEK_API_KEY")

    def test_meta_reports_providers(self):
        app = self._app(llm_provider="deepseek", embed_provider="siliconcloud")
        with TestClient(app) as client:
            meta = client.get("/api/meta").json()
        self.assertEqual(meta["llm_provider"], "deepseek")
        self.assertEqual(meta["llm_model"], "deepseek-chat")
        self.assertEqual(meta["embed_provider"], "siliconcloud")
        self.assertTrue(meta["llm_configured"])

    def test_meta_defaults_are_backward_compatible(self):
        app = self._app()
        with TestClient(app) as client:
            meta = client.get("/api/meta").json()
        self.assertFalse(meta["llm_configured"])
        self.assertIsNone(meta["llm_model"])
        self.assertTrue(meta["embedder"].startswith("median-hash-128"))

    def _chat_with_provider(self, provider: str, reply: dict, **settings_extra):
        def responder(_path, _body):
            return (200, reply)

        with fake_server(responder) as server:
            app = self._app(
                llm_provider=provider,
                llm_base_url=base_url(server),
                llm_model="demo-model",
                llm_api_key_env="TEST_LLM_KEY",
                **settings_extra,
            )
            with TestClient(app) as client:
                kb = client.post(f"{WS}/knowledge", json={"name": "制度库"}).json()
                self.assertEqual(
                    client.post(
                        f"{WS}/knowledge/{kb['id']}/document",
                        json={"name": "员工手册", "content": "入职满一年的员工每年享有 10 天带薪年假。"},
                    ).status_code,
                    201,
                )
                result = client.post(
                    f"{WS}/knowledge/{kb['id']}/chat",
                    json={"query": "年假", "mode": "blend", "top_k": 5},
                )
            calls = list(server.calls)
        return result, calls

    def test_chat_through_openai_compatible_provider(self):
        response, calls = self._chat_with_provider("custom", OPENAI_REPLY)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["answer_status"], "answered")
        self.assertEqual(data["answer"], "OpenAI 回答")
        self.assertEqual(data["llm_model"], "demo-model")
        self.assertTrue(calls)

    def test_chat_through_anthropic_provider(self):
        response, calls = self._chat_with_provider("anthropic", ANTHROPIC_REPLY)
        data = response.json()
        self.assertEqual(data["answer_status"], "answered")
        self.assertEqual(calls[0]["path"], "/v1/messages")

    def test_chat_through_gemini_provider(self):
        response, calls = self._chat_with_provider("gemini", GEMINI_REPLY)
        data = response.json()
        self.assertEqual(data["answer_status"], "answered")
        self.assertIn(":generateContent", calls[0]["path"])

    def test_chat_with_failing_provider_keeps_error_status(self):
        def responder(_path, _body):
            return (503, {"detail": "down"})

        with fake_server(responder) as server:
            app = self._app(
                llm_provider="custom",
                llm_base_url=base_url(server),
                llm_model="demo-model",
                llm_api_key_env="TEST_LLM_KEY",
            )
            with TestClient(app) as client:
                kb = client.post(f"{WS}/knowledge", json={"name": "制度库"}).json()
                client.post(
                    f"{WS}/knowledge/{kb['id']}/document",
                    json={"name": "手册", "content": "年假 10 天，需提前 3 天申请。"},
                )
                data = client.post(
                    f"{WS}/knowledge/{kb['id']}/chat", json={"query": "年假"}
                ).json()
        self.assertEqual(data["answer_status"], "llm_error")
        self.assertIn("LLM", data["error"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
