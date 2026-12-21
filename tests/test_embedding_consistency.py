"""Regression tests for blocking audit findings B1 / B2.

B1: the KB-scoped embedding config must be used by retrieval, chat, agent chat,
    document ingestion, vectorize and reembed; null follows the active DB default.
B2: edits/deletes racing an in-flight vectorize/reembed must not persist vectors
    computed from stale text; they return 409 `embedding_index_conflict` instead.
"""

from __future__ import annotations

import contextlib
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from mediankb import create_app
from mediankb.config import Settings
from mediankb.errors import ServiceError
from mediankb.models import Embedding, Knowledge
from mediankb.services import knowledge as knowledge_service

WS = "/api/workspace/default"


class _EmbedHandler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            body = {}
        self.server.calls.append({"path": self.path, "body": body})  # type: ignore[attr-defined]
        inputs = body.get("input")
        if isinstance(inputs, str):
            inputs = [inputs]
        rows = [{"index": i, "embedding": [0.1, 0.2, 0.3]} for i, _ in enumerate(inputs or [])]
        data = json.dumps({"data": rows}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_args):
        pass


class _EmbedServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        self.calls: list[dict] = []
        super().__init__(("127.0.0.1", 0), _EmbedHandler)


@contextlib.contextmanager
def fake_embed_server():
    server = _EmbedServer()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


class KbEmbedderBindingTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(Settings(db_path=Path(":memory:"), embedder_kind="hash", hash_dim=128))
        self.client = TestClient(self.app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def create_embed_config(self, model_name, server, *, is_default=False):
        r = self.client.post(
            "/api/model-configs",
            json={
                "category": "embedding",
                "provider": "custom",
                "model_name": model_name,
                "api_url": f"http://127.0.0.1:{server.server_port}/v1",
                "api_key": "sk-test-binding-1234",
                "enabled": True,
                "is_default": is_default,
            },
        )
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def create_kb(self):
        r = self.client.post(f"{WS}/knowledge", json={"name": "绑定测试库"})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def add_doc(self, kb_id, name, content):
        r = self.client.post(
            f"{WS}/knowledge/{kb_id}/document", json={"name": name, "content": content}
        )
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def embedding_models(self, kb_id):
        with self.app.state.session_factory() as session:
            rows = session.execute(
                select(Embedding.model).where(Embedding.knowledge_id == kb_id)
            ).all()
            return [row.model for row in rows]

    def test_non_default_kb_model_is_used_by_retrieval_chat_ingest_and_agent(self):
        with fake_embed_server() as default_server, fake_embed_server() as kb_server:
            self.create_embed_config("default-embed", default_server, is_default=True)
            kb_cfg = self.create_embed_config("kb-embed", kb_server, is_default=False)
            kb = self.create_kb()
            model_a = f"openai-compatible:default-embed@http://127.0.0.1:{default_server.server_port}/v1"
            model_b = f"openai-compatible:kb-embed@http://127.0.0.1:{kb_server.server_port}/v1"

            doc = self.add_doc(kb["id"], "手册", "# 标题\n\n年假 10 天，需提前申请。\n\n## 病假\n\n病假需要医院证明。")
            self.assertTrue(doc["document"]["vectorized"])
            self.assertEqual(set(self.embedding_models(kb["id"])), {model_a})

            rer = self.client.post(
                f"{WS}/knowledge/{kb['id']}/reembed", json={"embedding_config_id": kb_cfg["id"]}
            )
            self.assertEqual(rer.status_code, 200, rer.text)
            self.assertEqual(rer.json()["embedding_model"], model_b)
            self.assertEqual(set(self.embedding_models(kb["id"])), {model_b})
            a_calls_after_reembed = len(default_server.calls)
            b_calls = len(kb_server.calls)

            # hit_test (embedding mode) must query with B, not the global default A.
            hit = self.client.post(
                f"{WS}/knowledge/{kb['id']}/hit_test",
                json={"query": "年假 怎么申请", "mode": "embedding", "top_k": 3},
            )
            self.assertEqual(hit.status_code, 200, hit.text)
            self.assertGreater(len(kb_server.calls), b_calls)
            self.assertEqual(len(default_server.calls), a_calls_after_reembed)

            # direct KB chat also retrieves with B (no LLM configured -> no_llm).
            b_calls = len(kb_server.calls)
            chat = self.client.post(
                f"{WS}/knowledge/{kb['id']}/chat",
                json={"query": "年假 怎么申请", "mode": "embedding", "top_k": 3},
            )
            self.assertEqual(chat.status_code, 200, chat.text)
            self.assertEqual(chat.json()["answer_status"], "no_llm")
            self.assertGreater(len(kb_server.calls), b_calls)
            self.assertEqual(len(default_server.calls), a_calls_after_reembed)

            # New document ingestion must embed with B, keeping the whole KB on one model.
            b_calls = len(kb_server.calls)
            new_doc = self.add_doc(kb["id"], "新文档", "# 新内容\n\n新员工年假 20 天，需要提前申请。")
            self.assertEqual(new_doc["document"]["vectorized"], True)
            self.assertGreater(len(kb_server.calls), b_calls)
            self.assertEqual(set(self.embedding_models(kb["id"])), {model_b})
            self.assertEqual(len(default_server.calls), a_calls_after_reembed)

            # Agent chat linked to this KB must resolve the KB binding as well.
            app_r = self.client.post(
                "/api/apps",
                json={
                    "name": "绑定测试智能体",
                    "app_type": "simple",
                    "knowledge_id": kb["id"],
                    "mode": "embedding",
                    "top_k": 3,
                },
            )
            self.assertEqual(app_r.status_code, 201, app_r.text)
            app_id = app_r.json()["id"]
            b_calls = len(kb_server.calls)
            agent_chat = self.client.post(f"/api/apps/{app_id}/chat", json={"query": "年假 怎么申请"})
            self.assertEqual(agent_chat.status_code, 200, agent_chat.text)
            self.assertEqual(agent_chat.json()["answer_status"], "no_llm")
            self.assertGreater(len(kb_server.calls), b_calls)
            self.assertEqual(len(default_server.calls), a_calls_after_reembed)

    def test_reembed_null_follows_active_db_default_not_env_hash(self):
        with fake_embed_server() as server:
            self.create_embed_config("active-default", server, is_default=True)
            kb = self.create_kb()
            expected = f"openai-compatible:active-default@http://127.0.0.1:{server.server_port}/v1"
            self.assertEqual(kb["embedding_model"], expected)
            doc = self.add_doc(kb["id"], "手册", "# 标题\n\n年假 10 天。\n\n## 病假\n\n病假证明。")
            self.assertTrue(doc["document"]["vectorized"])
            calls_before = len(server.calls)
            rer = self.client.post(f"{WS}/knowledge/{kb['id']}/reembed", json={})
            self.assertEqual(rer.status_code, 200, rer.text)
            self.assertEqual(rer.json()["embedding_model"], expected)
            self.assertGreater(len(server.calls), calls_before)
            self.assertNotIn("embedding_config_id", rer.json()["knowledge"]["meta"])
            hit = self.client.post(
                f"{WS}/knowledge/{kb['id']}/hit_test",
                json={"query": "年假", "mode": "embedding", "top_k": 3},
            )
            self.assertEqual(hit.status_code, 200, hit.text)


class BlockingEmbedder:
    """Wraps the real hash embedder and blocks inside embed_documents."""

    def __init__(self, inner):
        self.inner = inner
        self.name = inner.name
        self.started = threading.Event()
        self.release = threading.Event()

    def embed_documents(self, texts):
        self.started.set()
        if not self.release.wait(10):
            raise RuntimeError("embedding release timed out")
        return self.inner.embed_documents(texts)

    def embed_query(self, text):
        return self.inner.embed_query(text)


class EmbeddingConcurrencyTests(unittest.TestCase):
    TEXT = "# 标题\n\n旧内容 alpha beta gamma。\n\n## 第二节\n\n另一段内容 delta。"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = create_app(
            Settings(db_path=Path(self.tmp.name) / "concurrency.db", embedder_kind="hash", hash_dim=128)
        )
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def create_kb_doc(self, vectorize):
        kb_r = self.client.post(f"{WS}/knowledge", json={"name": "并发测试库"})
        self.assertEqual(kb_r.status_code, 201, kb_r.text)
        kb = kb_r.json()
        doc_r = self.client.post(
            f"{WS}/knowledge/{kb['id']}/document",
            json={"name": "并发手册", "content": self.TEXT, "vectorize": vectorize},
        )
        self.assertEqual(doc_r.status_code, 201, doc_r.text)
        return kb, doc_r.json()["document"]

    def paragraphs(self, kb_id, doc_id):
        r = self.client.get(f"{WS}/knowledge/{kb_id}/document/{doc_id}/paragraph")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["items"]

    def embedding_rows(self, doc_id):
        with self.app.state.session_factory() as session:
            return session.scalar(
                select(func.count()).select_from(Embedding).where(Embedding.document_id == doc_id)
            ) or 0

    def start_worker(self, target, errors, results):
        def run():
            try:
                results.append(target())
            except Exception as exc:  # collected for assertions
                errors.append(exc)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread

    def test_vectorize_aborts_when_paragraph_changes_during_embedding(self):
        kb, doc = self.create_kb_doc(vectorize=False)
        paras = self.paragraphs(kb["id"], doc["id"])
        target = paras[0]
        session = self.app.state.session_factory()
        knowledge = session.get(Knowledge, kb["id"])
        blocker = BlockingEmbedder(self.app.state.embedder)
        errors: list[Exception] = []
        results: list[dict] = []

        thread = self.start_worker(
            lambda: knowledge_service.vectorize_documents(
                session, knowledge, document_ids=[], embedder=blocker
            ),
            errors,
            results,
        )
        self.assertTrue(blocker.started.wait(5), "vectorize never reached embedding")
        new_content = "新的内容 gamma delta epsilon，更长一些的正文用于检查字符数。"
        patched = self.client.patch(
            f"{WS}/knowledge/{kb['id']}/document/{doc['id']}/paragraph/{target['id']}",
            json={"content": new_content},
        )
        self.assertEqual(patched.status_code, 200, patched.text)
        blocker.release.set()
        thread.join(10)
        self.assertFalse(thread.is_alive())
        session.close()

        self.assertEqual(results, [])
        self.assertEqual(len(errors), 1, errors)
        self.assertIsInstance(errors[0], ServiceError)
        self.assertEqual(errors[0].status_code, 409)
        self.assertEqual(errors[0].code, "embedding_index_conflict")
        self.assertEqual(self.embedding_rows(doc["id"]), 0)
        after = self.client.get(f"{WS}/knowledge/{kb['id']}/document/{doc['id']}").json()
        self.assertFalse(after["vectorized"])
        # B2 also verifies the char_length stale-value fix (autoflush=False).
        self.assertEqual(after["char_length"], sum(len(p["content"]) for p in self.paragraphs(kb["id"], doc["id"])))

    def test_reembed_aborts_when_paragraph_changes_during_embedding(self):
        kb, doc = self.create_kb_doc(vectorize=True)
        paras = self.paragraphs(kb["id"], doc["id"])
        self.assertGreaterEqual(len(paras), 2)
        old_count = self.embedding_rows(doc["id"])
        target = paras[0]
        session = self.app.state.session_factory()
        knowledge = session.get(Knowledge, kb["id"])
        old_model = knowledge.embedding_model
        blocker = BlockingEmbedder(self.app.state.embedder)
        errors: list[Exception] = []
        results: list[dict] = []

        thread = self.start_worker(
            lambda: knowledge_service.reembed_knowledge(
                session, knowledge, embedder=blocker, embedding_config_id=None
            ),
            errors,
            results,
        )
        self.assertTrue(blocker.started.wait(5), "reembed never reached embedding")
        patched = self.client.patch(
            f"{WS}/knowledge/{kb['id']}/document/{doc['id']}/paragraph/{target['id']}",
            json={"content": "重嵌入期间改成了全新内容 sigma tau。"},
        )
        self.assertEqual(patched.status_code, 200, patched.text)
        blocker.release.set()
        thread.join(10)
        self.assertFalse(thread.is_alive())
        session.close()

        self.assertEqual(results, [])
        self.assertEqual(len(errors), 1, errors)
        self.assertEqual(errors[0].status_code, 409)
        self.assertEqual(errors[0].code, "embedding_index_conflict")
        # reembed aborted before deleting anything: only the edit's own
        # embedding invalidation is gone (old_count - 1), never a stale rewrite.
        self.assertEqual(self.embedding_rows(doc["id"]), old_count - 1)
        after_kb = self.client.get(f"{WS}/knowledge/{kb['id']}").json()
        self.assertEqual(after_kb["embedding_model"], old_model)
        after_doc = self.client.get(f"{WS}/knowledge/{kb['id']}/document/{doc['id']}").json()
        self.assertFalse(after_doc["vectorized"])

    def test_reembed_conflict_instead_of_500_when_document_deleted_during_embedding(self):
        kb, doc = self.create_kb_doc(vectorize=True)
        session = self.app.state.session_factory()
        knowledge = session.get(Knowledge, kb["id"])
        blocker = BlockingEmbedder(self.app.state.embedder)
        errors: list[Exception] = []
        results: list[dict] = []

        thread = self.start_worker(
            lambda: knowledge_service.reembed_knowledge(
                session, knowledge, embedder=blocker, embedding_config_id=None
            ),
            errors,
            results,
        )
        self.assertTrue(blocker.started.wait(5), "reembed never reached embedding")
        deleted = self.client.delete(f"{WS}/knowledge/{kb['id']}/document/{doc['id']}")
        self.assertEqual(deleted.status_code, 204, deleted.text)
        blocker.release.set()
        thread.join(10)
        self.assertFalse(thread.is_alive())
        session.close()

        self.assertEqual(results, [])
        self.assertEqual(len(errors), 1, errors)
        self.assertEqual(errors[0].status_code, 409)
        self.assertEqual(errors[0].code, "embedding_index_conflict")
        self.assertEqual(self.embedding_rows(doc["id"]), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
