"""Paragraph editing: title/content PATCH, posting rebuild, vector invalidation."""

from __future__ import annotations

import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from mediankb import create_app
from mediankb.config import Settings

WS = "/api/workspace/default"


def make_app():
    return create_app(Settings(db_path=Path(":memory:"), embedder_kind="hash", hash_dim=128))


class ParagraphEditTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(make_app())
        self.client.__enter__()
        self.kb = self.client.post(f"{WS}/knowledge", json={"name": "制度库"}).json()
        created = self.client.post(
            f"{WS}/knowledge/{self.kb['id']}/document",
            json={"name": "手册", "content": "# 制度\n\n年假 10 天，需提前 3 天申请。\n\n## 病假\n\n病假需要医院诊断证明。"},
        )
        self.assertEqual(created.status_code, 201, created.text)
        self.doc = created.json()["document"]
        items = self.client.get(
            f"{WS}/knowledge/{self.kb['id']}/document/{self.doc['id']}/paragraph"
        ).json()["items"]
        self.items = items
        self.sick = next(p for p in items if "医院诊断证明" in p["content"])
        self.base = f"{WS}/knowledge/{self.kb['id']}/document/{self.doc['id']}/paragraph"

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def test_edit_rebuilds_postings_and_invalidates_vectors(self):
        self.assertTrue(self.doc["vectorized"])
        r = self.client.patch(
            f"{self.base}/{self.sick['id']}",
            json={"title": "员工手册 > 病假管理", "content": "病假需要三甲医院证明 ABCXYZ 特有病假条款"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertEqual(data["title"], "病假管理")
        self.assertEqual(data["heading_path"], ["员工手册", "病假管理"])
        self.assertEqual(data["heading"], "员工手册 > 病假管理")
        self.assertEqual(data["content"], "病假需要三甲医院证明 ABCXYZ 特有病假条款")
        self.assertGreater(data["token_count"], 0)

        # old BM25 postings are gone, new terms are searchable
        kb_path = f"{WS}/knowledge/{self.kb['id']}"
        old = self.client.post(f"{kb_path}/hit_test", json={"query": "诊断", "mode": "keywords", "top_k": 5}).json()
        self.assertFalse(any(h["paragraph_id"] == self.sick["id"] for h in old["hits"]))
        new = self.client.post(f"{kb_path}/hit_test", json={"query": "ABCXYZ", "mode": "keywords", "top_k": 5}).json()
        self.assertTrue(any(h["paragraph_id"] == self.sick["id"] for h in new["hits"]))

        # the edited paragraph's old vector is invalidated -> document becomes 待向量化
        doc = self.client.get(f"{kb_path}/document/{self.doc['id']}").json()
        self.assertFalse(doc["vectorized"])
        # dense search no longer contains the stale edited paragraph
        dense = self.client.post(f"{kb_path}/hit_test", json={"query": "病假 ABCXYZ", "mode": "embedding", "top_k": 5}).json()
        self.assertFalse(any(h["paragraph_id"] == self.sick["id"] for h in dense["hits"]))

        # clicking 向量化 re-embeds the document and the edited paragraph comes back in dense search
        vec = self.client.post(f"{kb_path}/documents/vectorize", json={"document_ids": []})
        self.assertEqual(vec.status_code, 200, vec.text)
        self.assertEqual(vec.json()["documents"], 1)
        self.assertTrue(self.client.get(f"{kb_path}/document/{self.doc['id']}").json()["vectorized"])
        dense2 = self.client.post(f"{kb_path}/hit_test", json={"query": "病假 ABCXYZ", "mode": "embedding", "top_k": 5}).json()
        self.assertTrue(any(h["paragraph_id"] == self.sick["id"] for h in dense2["hits"]))

    def test_title_only_edit_also_invalidates_vectors_and_updates_heading(self):
        aid = self.items[0]["id"]
        r = self.client.patch(f"{self.base}/{aid}", json={"title": "新总览"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["heading_path"], ["新总览"])
        doc = self.client.get(f"{WS}/knowledge/{self.kb['id']}/document/{self.doc['id']}").json()
        self.assertFalse(doc["vectorized"])

    def test_validation_and_scoping(self):
        aid = self.sick["id"]
        for body in ({"content": "   "}, {"title": "   "}, {"title": "x" * 257}, {"content": "x" * 100001}):
            with self.subTest(body=str(body)[:40]):
                r = self.client.patch(f"{self.base}/{aid}", json=body)
                self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(
            self.client.patch(f"{self.base}/nope", json={"content": "x"}).status_code, 404
        )
        # paragraph id from another document / knowledge base
        other_doc = self.client.post(
            f"{WS}/knowledge/{self.kb['id']}/document", json={"name": "另一份", "content": "其他内容 hello world"}
        ).json()["document"]
        r = self.client.patch(
            f"{WS}/knowledge/{self.kb['id']}/document/{other_doc['id']}/paragraph/{aid}",
            json={"content": "x"},
        )
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["error"]["code"], "paragraph_not_found")


if __name__ == "__main__":
    unittest.main(verbosity=2)
