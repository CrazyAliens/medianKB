"""Model configuration: 9 categories, API URL + encrypted key, runtime defaults."""

from __future__ import annotations

import contextlib
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select, text

from mediankb import create_app
from mediankb.config import Settings
from mediankb.models import ModelConfig

WS = "/api/workspace/default"
CATEGORY_KEYS = [
    "llm", "embedding", "rerank", "asr", "tts", "vision",
    "image_generation", "image_to_video", "text_to_video",
]


class _Handler(BaseHTTPRequestHandler):
    def _reply(self, payload, status=200):
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            body = {}
        self.server.calls.append({"path": self.path, "headers": dict(self.headers), "body": body})  # type: ignore[attr-defined]
        fn = self.server.responder  # type: ignore[attr-defined]
        status, payload = fn(self.path, body)
        self._reply(payload, status)

    def log_message(self, *_args):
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


def lower_headers(call):
    return {key.lower(): value for key, value in call["headers"].items()}


def make_app(**overrides):
    params = {"db_path": Path(":memory:"), "embedder_kind": "hash", "hash_dim": 128}
    params.update(overrides)
    return create_app(Settings(**params))


class CategoryApiTests(unittest.TestCase):
    def test_categories_cover_nine_types(self):
        with TestClient(make_app()) as client:
            data = client.get("/api/model-categories").json()
        keys = [item["key"] for item in data["items"]]
        self.assertEqual(keys, CATEGORY_KEYS)
        labels = {item["key"]: item["label"] for item in data["items"]}
        self.assertEqual(labels["llm"], "大语言模型")
        self.assertEqual(labels["embedding"], "向量模型")
        self.assertEqual(labels["rerank"], "重排模型")
        self.assertEqual(labels["asr"], "语音识别")
        self.assertEqual(labels["tts"], "语音合成")
        self.assertEqual(labels["vision"], "视觉模型")
        self.assertEqual(labels["image_generation"], "图片生成")
        self.assertEqual(labels["image_to_video"], "图生视频")
        self.assertEqual(labels["text_to_video"], "文生视频")
        runtime = {item["key"] for item in data["items"] if item["runtime"]}
        self.assertEqual(runtime, {"llm", "embedding"})


class ModelConfigCrudTests(unittest.TestCase):
    def setUp(self):
        self.app = make_app()
        self.client = TestClient(self.app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def payload(self, **extra):
        base = {
            "category": "llm",
            "provider": "deepseek",
            "model_name": "deepseek-chat",
            "api_url": "https://api.deepseek.com",
            "api_key": "sk-model-secret-1234",
            "is_default": True,
        }
        base.update(extra)
        return base

    def test_create_hides_key_and_is_active(self):
        r = self.client.post("/api/model-configs", json=self.payload())
        self.assertEqual(r.status_code, 201, r.text)
        data = r.json()
        self.assertNotIn("sk-model-secret-1234", r.text)
        self.assertEqual(data["category"], "llm")
        self.assertEqual(data["category_label"], "大语言模型")
        self.assertEqual(data["provider_name"], "DeepSeek")
        self.assertEqual(data["model_name"], "deepseek-chat")
        self.assertEqual(data["api_url"], "https://api.deepseek.com")
        self.assertTrue(data["api_key_set"])
        self.assertEqual(data["api_key_hint"], "sk***1234")
        self.assertTrue(data["is_active"])
        self.assertTrue(data["runtime"])
        self.assertEqual(data["name"], "DeepSeek · deepseek-chat")
        # Stored encrypted, never plaintext.
        with self.app.state.session_factory() as session:
            row = session.scalar(select(ModelConfig))
            self.assertNotIn(b"sk-model-secret-1234", row.api_key_cipher)
            raw = session.execute(text("SELECT api_key_cipher FROM model_config")).scalar_one()
            self.assertNotIn(b"sk-model-secret-1234", raw)
        # Legacy per-provider credential table stays untouched.
        self.assertEqual(self.client.get("/api/credentials").json()["total"], 0)

    def test_list_filter_by_category(self):
        self.client.post("/api/model-configs", json=self.payload())
        self.client.post(
            "/api/model-configs",
            json=self.payload(
                category="embedding", provider="siliconcloud", model_name="BAAI/bge-m3",
                api_url="https://api.siliconflow.cn/v1", api_key="sk-embed-12345678",
            ),
        )
        self.client.post(
            "/api/model-configs",
            json=self.payload(category="rerank", provider="custom", model_name="bge-reranker",
                              api_url="http://127.0.0.1:9997/v1", api_key="sk-rerank-123456", is_default=False),
        )
        self.assertEqual(self.client.get("/api/model-configs").json()["total"], 3)
        emb = self.client.get("/api/model-configs?category=embedding").json()
        self.assertEqual(emb["total"], 1)
        self.assertEqual(emb["items"][0]["model_name"], "BAAI/bge-m3")
        self.assertEqual(emb["items"][0]["api_key_hint"], "sk***5678")
        self.assertTrue(emb["items"][0]["is_active"])
        bad = self.client.get("/api/model-configs?category=nope")
        self.assertEqual(bad.status_code, 422)

    def test_only_one_default_per_category(self):
        first = self.client.post("/api/model-configs", json=self.payload(name="A")).json()
        second = self.client.post(
            "/api/model-configs", json=self.payload(name="B", model_name="deepseek-reasoner")
        ).json()
        self.assertTrue(first["is_active"])
        self.assertTrue(second["is_active"])
        a = self.client.get(f"/api/model-configs/{first['id']}").json()
        b = self.client.get(f"/api/model-configs/{second['id']}").json()
        self.assertFalse(a["is_default"])
        self.assertTrue(b["is_default"])
        other_cat = self.client.post(
            "/api/model-configs",
            json=self.payload(category="embedding", provider="siliconcloud", model_name="BAAI/bge-m3",
                              api_url="https://api.siliconflow.cn/v1"),
        ).json()
        # First enabled config of a category becomes its default automatically.
        self.assertTrue(other_cat["is_default"])
        self.assertTrue(other_cat["is_active"])  # embedding is a runtime category
        self.assertTrue(other_cat["runtime"])

    def test_non_runtime_category_is_stored_but_not_active(self):
        rerank = self.client.post(
            "/api/model-configs",
            json=self.payload(category="rerank", provider="custom", model_name="bge-reranker-v2",
                              api_url="http://127.0.0.1:9997/v1"),
        )
        self.assertEqual(rerank.status_code, 201, rerank.text)
        data = rerank.json()
        self.assertEqual(data["category_label"], "重排模型")
        self.assertTrue(data["is_default"])
        self.assertFalse(data["is_active"])
        self.assertFalse(data["runtime"])
        tts = self.client.post(
            "/api/model-configs",
            json=self.payload(category="tts", provider="custom", model_name="cosyvoice",
                              api_url="http://127.0.0.1:9997/v1"),
        ).json()
        self.assertEqual(tts["category_label"], "语音合成")
        self.assertFalse(tts["is_active"])

    def test_validation_errors(self):
        cases = [
            ({"api_url": None, "provider": "custom"}, 422, "api_url_required"),
            ({"api_url": "ftp://example.com"}, 422, "invalid_api_url"),
            ({"provider": "nope"}, 422, "provider_invalid"),
            ({"model_name": "   "}, 422, "validation_error"),
            ({"category": "embedding", "provider": "deepseek"}, 422, "provider_capability_mismatch"),
            ({"provider": "hash"}, 422, "provider_capability_mismatch"),
            ({"category": "unknown_category"}, 422, "validation_error"),
        ]
        for extra, status, code in cases:
            with self.subTest(extra=extra):
                r = self.client.post("/api/model-configs", json=self.payload(**extra))
                self.assertEqual(r.status_code, status, r.text)
                self.assertEqual(r.json()["error"]["code"], code)

    def test_builtin_embedding_provider_needs_no_url(self):
        r = self.client.post(
            "/api/model-configs",
            json=self.payload(category="embedding", provider="hash", model_name="median-hash-128", api_url=None),
        )
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["api_url"], "")
        self.assertTrue(r.json()["is_active"])

    def test_patch_keeps_key_and_validates(self):
        created = self.client.post("/api/model-configs", json=self.payload()).json()
        cid = created["id"]
        r = self.client.patch(f"/api/model-configs/{cid}", json={"api_url": "https://api.deepseek.com/v2", "model_name": "deepseek-reasoner"})
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertEqual(data["api_url"], "https://api.deepseek.com/v2")
        self.assertEqual(data["model_name"], "deepseek-reasoner")
        self.assertTrue(data["api_key_set"])
        self.assertEqual(data["api_key_hint"], "sk***1234")
        r = self.client.patch(f"/api/model-configs/{cid}", json={"api_key": "sk-rotated-key-5678"})
        self.assertEqual(r.json()["api_key_hint"], "sk***5678")
        self.assertNotIn("sk-rotated-key-5678", r.text)
        r = self.client.patch(f"/api/model-configs/{cid}", json={"clear_api_key": True})
        self.assertFalse(r.json()["api_key_set"])
        self.assertEqual(r.json()["api_key_hint"], "")
        for body in ({"model_name": None}, {"api_url": None}, {"enabled": None}, {"is_default": None}):
            with self.subTest(body=body):
                self.assertEqual(self.client.patch(f"/api/model-configs/{cid}", json=body).status_code, 422)
        self.assertEqual(self.client.patch(f"/api/model-configs/{cid}", json={"api_url": "nope"}).status_code, 422)
        self.assertEqual(self.client.patch(f"/api/model-configs/{cid}", json={"category": "embedding"}).status_code, 422)

    def test_patch_is_default_switches(self):
        a = self.client.post("/api/model-configs", json=self.payload(name="A")).json()
        b = self.client.post("/api/model-configs", json=self.payload(name="B", is_default=False)).json()
        self.assertFalse(b["is_default"])
        r = self.client.patch(f"/api/model-configs/{b['id']}", json={"is_default": True})
        self.assertTrue(r.json()["is_active"])
        self.assertFalse(self.client.get(f"/api/model-configs/{a['id']}").json()["is_active"])
        r = self.client.patch(f"/api/model-configs/{b['id']}", json={"enabled": False})
        self.assertFalse(r.json()["is_active"])
        self.assertFalse(self.client.get("/api/meta").json()["llm_configured"])

    def test_delete(self):
        cid = self.client.post("/api/model-configs", json=self.payload()).json()["id"]
        self.assertEqual(self.client.delete(f"/api/model-configs/{cid}").status_code, 204)
        self.assertEqual(self.client.get(f"/api/model-configs/{cid}").status_code, 404)
        self.assertEqual(self.client.delete(f"/api/model-configs/{cid}").status_code, 404)
        self.assertEqual(self.client.get("/api/model-configs").json()["total"], 0)

    def test_meta_reflects_default_llm_config(self):
        self.client.post("/api/model-configs", json=self.payload())
        meta = self.client.get("/api/meta").json()
        self.assertTrue(meta["llm_configured"])
        self.assertEqual(meta["llm_model"], "deepseek-chat")
        self.assertEqual(meta["llm_provider"], "deepseek")


class RuntimeTests(unittest.TestCase):
    def test_active_llm_config_drives_chat(self):
        def responder(path, body):
            return 200, {"choices": [{"message": {"content": "来自动态配置的回答"}}]}

        with fake_server(responder) as server:
            app = make_app()
            with TestClient(app) as client:
                created = client.post(
                    "/api/model-configs",
                    json={
                        "category": "llm", "provider": "custom", "model_name": "studio-llm",
                        "api_url": f"http://127.0.0.1:{server.server_port}/v1",
                        "api_key": "sk-dynamic-llm-key", "is_default": True,
                    },
                )
                self.assertEqual(created.status_code, 201, created.text)
                meta = client.get("/api/meta").json()
                self.assertTrue(meta["llm_configured"])
                self.assertEqual(meta["llm_model"], "studio-llm")
                self.assertEqual(meta["llm_provider"], "custom")
                kb = client.post(f"{WS}/knowledge", json={"name": "制度库"}).json()
                client.post(f"{WS}/knowledge/{kb['id']}/document", json={"name": "手册", "content": "年假 10 天，需提前 3 天申请。"})
                response = client.post(f"{WS}/knowledge/{kb['id']}/chat", json={"query": "年假"})
                self.assertEqual(response.status_code, 200, response.text)
                data = response.json()
                self.assertEqual(data["answer_status"], "answered")
                self.assertEqual(data["answer"], "来自动态配置的回答")
                self.assertEqual(data["llm_model"], "studio-llm")
                self.assertTrue(server.calls)
                call = server.calls[0]
                self.assertEqual(call["path"], "/v1/chat/completions")
                self.assertEqual(call["body"]["model"], "studio-llm")
                self.assertEqual(lower_headers(call)["authorization"], "Bearer sk-dynamic-llm-key")
                # Disabling the default makes the runtime fall back to "no LLM".
                cid = created.json()["id"]
                client.patch(f"/api/model-configs/{cid}", json={"enabled": False})
                self.assertFalse(client.get("/api/meta").json()["llm_configured"])
                again = client.post(f"{WS}/knowledge/{kb['id']}/chat", json={"query": "年假"}).json()
                self.assertEqual(again["answer_status"], "no_llm")

    def test_active_embedding_config_drives_ingest_and_search(self):
        def embed_one(text_value):
            return [float(len(text_value) + 1), 1.0, 2.0]

        def responder(path, body):
            inputs = body.get("input")
            if isinstance(inputs, str):
                inputs = [inputs]
            rows = [{"index": i, "embedding": embed_one(str(t))} for i, t in enumerate(inputs or [])]
            return 200, {"data": rows}

        with fake_server(responder) as server:
            app = make_app()
            with TestClient(app) as client:
                created = client.post(
                    "/api/model-configs",
                    json={
                        "category": "embedding", "provider": "custom", "model_name": "dynamic-embed",
                        "api_url": f"http://127.0.0.1:{server.server_port}/v1",
                        "api_key": "sk-dynamic-embed-key",
                    },
                )
                self.assertEqual(created.status_code, 201, created.text)
                meta = client.get("/api/meta").json()
                self.assertEqual(meta["embedder"], f"openai-compatible:dynamic-embed@http://127.0.0.1:{server.server_port}/v1")
                self.assertEqual(meta["embed_provider"], "custom")
                self.assertEqual(meta["embedder_kind"], "custom")
                kb = client.post(f"{WS}/knowledge", json={"name": "动态向量库"}).json()
                self.assertIn("dynamic-embed", kb["embedding_model"])
                doc = client.post(f"{WS}/knowledge/{kb['id']}/document", json={"name": "手册", "content": "# 制度\n\n年假 10 天，需提前 3 天申请。\n\n## 病假\n\n病假需要医院诊断证明。"})
                self.assertEqual(doc.status_code, 201, doc.text)
                self.assertEqual(doc.json()["dimension"], 3)
                hits = client.post(f"{WS}/knowledge/{kb['id']}/hit_test", json={"query": "年假", "mode": "embedding", "top_k": 3})
                self.assertEqual(hits.status_code, 200, hits.text)
                self.assertGreater(len(hits.json()["hits"]), 0)
                self.assertTrue(server.calls)
                self.assertTrue(all(call["path"] == "/v1/embeddings" for call in server.calls))
                self.assertTrue(all(call["body"]["model"] == "dynamic-embed" for call in server.calls))
                self.assertTrue(
                    all(lower_headers(call).get("authorization") == "Bearer sk-dynamic-embed-key" for call in server.calls)
                )

    def test_gemini_config_failure_does_not_leak_key(self):
        app = make_app()
        secret = "sk-gemini-MODELSECRET123"
        with TestClient(app) as client:
            created = client.post(
                "/api/model-configs",
                json={
                    "category": "embedding", "provider": "gemini", "model_name": "models/text-embedding-004",
                    "api_url": "http://127.0.0.1:9", "api_key": secret,
                },
            )
            self.assertEqual(created.status_code, 201, created.text)
            kb = client.post(f"{WS}/knowledge", json={"name": "k"}).json()
            r = client.post(f"{WS}/knowledge/{kb['id']}/document", json={"name": "d", "content": "# t\n\nhello world content here"})
            self.assertEqual(r.status_code, 502, r.text)
            self.assertEqual(r.json()["error"]["code"], "embedding_error")
            self.assertNotIn(secret, r.text)
            self.assertNotIn("key=", r.text)

    def test_model_config_persists_with_key_in_file_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "kb.db"
            app1 = make_app(db_path=db_path)
            with TestClient(app1) as client:
                created = client.post(
                    "/api/model-configs",
                    json={
                        "category": "llm", "provider": "custom", "model_name": "persist-llm",
                        "api_url": "http://127.0.0.1:9/v1", "api_key": "sk-persist-model-key",
                    },
                )
                self.assertEqual(created.status_code, 201, created.text)
            self.assertTrue((Path(tmp) / ".credential.key").exists())
            app2 = make_app(db_path=db_path)
            with TestClient(app2) as client:
                listed = client.get("/api/model-configs").json()
                self.assertEqual(listed["total"], 1)
                self.assertTrue(listed["items"][0]["api_key_set"])
                self.assertEqual(listed["items"][0]["api_key_hint"], "sk***-key")
                meta = client.get("/api/meta").json()
                self.assertTrue(meta["llm_configured"])
                self.assertEqual(meta["llm_model"], "persist-llm")


if __name__ == "__main__":
    unittest.main(verbosity=2)
