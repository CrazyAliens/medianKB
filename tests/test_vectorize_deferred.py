"""Upload-then-vectorize flow (v0.13.0): upload splits/indexes only; 向量化 builds embeddings."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from mediankb import create_app
from mediankb.config import Settings
from mediankb.core.embeddings import EmbeddingError

WS = "/api/workspace/default"
TEXT = "# 制度\n\n年假 10 天，需提前 3 天申请。\n\n## 病假\n\n病假需要医院诊断证明。"


def make_app():
    return create_app(Settings(db_path=Path(":memory:"), embedder_kind="hash", hash_dim=128))


class DeferredVectorizeTests(unittest.TestCase):
    def setUp(self):
        self.app = make_app()
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.kb = self.client.post(f"{WS}/knowledge", json={"name": "制度库"}).json()
        self.kb_id = self.kb["id"]

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def add_text(self, **extra):
        payload = {"name": "手册", "content": TEXT, "vectorize": False}
        payload.update(extra)
        return self.client.post(f"{WS}/knowledge/{self.kb_id}/document", json=payload)

    def test_upload_splits_without_embedding_then_vectorize(self):
        r = self.add_text()
        self.assertEqual(r.status_code, 201, r.text)
        data = r.json()
        self.assertEqual(data["embedded"], 0)
        self.assertEqual(data["dimension"], 0)
        self.assertGreaterEqual(data["paragraph_count"], 2)
        self.assertFalse(data["document"]["vectorized"])
        doc_id = data["document"]["id"]

        listed = self.client.get(f"{WS}/knowledge/{self.kb_id}/document").json()
        self.assertEqual(listed["items"][0]["vectorized"], False)
        self.assertEqual(listed["items"][0]["paragraph_count"], data["paragraph_count"])

        # BM25 postings already exist right after upload, so keyword search works.
        keyword = self.client.post(
            f"{WS}/knowledge/{self.kb_id}/hit_test", json={"query": "年假提前", "mode": "keywords", "top_k": 3}
        )
        self.assertEqual(keyword.status_code, 200, keyword.text)
        self.assertTrue(keyword.json()["hits"])
        dense_before = self.client.post(
            f"{WS}/knowledge/{self.kb_id}/hit_test", json={"query": "年假提前", "mode": "embedding", "top_k": 3}
        )
        self.assertEqual(dense_before.json()["hits"], [])

        vec = self.client.post(f"{WS}/knowledge/{self.kb_id}/documents/vectorize", json={"document_ids": []})
        self.assertEqual(vec.status_code, 200, vec.text)
        result = vec.json()
        self.assertEqual(result["documents"], 1)
        self.assertEqual(result["embedded"], data["paragraph_count"])
        self.assertEqual(result["dimension"], 128)
        self.assertTrue(result["embedding_model"].startswith("median-hash-128"))

        after = self.client.get(f"{WS}/knowledge/{self.kb_id}/document/{doc_id}").json()
        self.assertTrue(after["vectorized"])
        dense_after = self.client.post(
            f"{WS}/knowledge/{self.kb_id}/hit_test", json={"query": "年假提前", "mode": "embedding", "top_k": 3}
        )
        self.assertTrue(dense_after.json()["hits"])

        # Nothing pending left -> an empty selection is a no-op.
        again = self.client.post(f"{WS}/knowledge/{self.kb_id}/documents/vectorize", json={"document_ids": []})
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.json()["documents"], 0)
        self.assertEqual(again.json()["embedded"], 0)

        # Explicit selection re-vectorizes (replaces) that document's embeddings.
        redo = self.client.post(f"{WS}/knowledge/{self.kb_id}/documents/vectorize", json={"document_ids": [doc_id]})
        self.assertEqual(redo.status_code, 200, redo.text)
        self.assertEqual(redo.json()["documents"], 1)
        self.assertEqual(redo.json()["embedded"], data["paragraph_count"])

    def test_multipart_upload_without_vectorize(self):
        r = self.client.post(
            f"{WS}/knowledge/{self.kb_id}/document/upload",
            files={"file": ("a.txt", TEXT.encode("utf-8"), "text/plain")},
            data={"vectorize": "false"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        data = r.json()
        self.assertEqual(data["embedded"], 0)
        self.assertFalse(data["document"]["vectorized"])
        self.assertGreaterEqual(data["document"]["paragraph_count"], 2)
        vec = self.client.post(f"{WS}/knowledge/{self.kb_id}/documents/vectorize", json={"document_ids": []})
        self.assertEqual(vec.json()["documents"], 1)
        self.assertGreaterEqual(vec.json()["embedded"], 2)

    def test_default_api_upload_still_auto_vectorizes(self):
        # API callers that do not pass vectorize keep the historical behaviour.
        r = self.client.post(
            f"{WS}/knowledge/{self.kb_id}/document", json={"name": "自动", "content": TEXT}
        )
        self.assertEqual(r.status_code, 201, r.text)
        self.assertGreater(r.json()["embedded"], 0)
        self.assertTrue(r.json()["document"]["vectorized"])

    def test_vectorize_failure_leaves_document_pending_and_unchanged(self):
        doc_id = self.add_text().json()["document"]["id"]
        with mock.patch.object(
            self.app.state.embedder, "embed_documents", side_effect=EmbeddingError("invalid api key")
        ):
            r = self.client.post(f"{WS}/knowledge/{self.kb_id}/documents/vectorize", json={"document_ids": []})
        self.assertEqual(r.status_code, 502, r.text)
        self.assertEqual(r.json()["error"]["code"], "embedding_error")
        after = self.client.get(f"{WS}/knowledge/{self.kb_id}/document/{doc_id}").json()
        self.assertFalse(after["vectorized"])
        self.assertGreaterEqual(after["paragraph_count"], 2)
        # Retry succeeds once the provider works again.
        ok = self.client.post(f"{WS}/knowledge/{self.kb_id}/documents/vectorize", json={"document_ids": []})
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(ok.json()["documents"], 1)

    def test_vectorize_unknown_document_is_404(self):
        self.add_text()
        r = self.client.post(f"{WS}/knowledge/{self.kb_id}/documents/vectorize", json={"document_ids": ["nope"]})
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["error"]["code"], "document_not_found")
        listed = self.client.get(f"{WS}/knowledge/{self.kb_id}/document").json()
        self.assertFalse(listed["items"][0]["vectorized"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
