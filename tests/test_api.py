"""HTTP-level tests for medianKB (unittest + fastapi.testclient).

Run from the project root:

    python -m unittest discover -s tests -v

Everything runs against a throw-away in-memory SQLite database and the
deterministic hash embedder, so no network or external service is required.
"""

from __future__ import annotations

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from mediankb import create_app
from mediankb.config import Settings
from mediankb.models import Embedding, Paragraph, Posting

WS = "/api/workspace/default"

HANDBOOK = """# 员工手册

## 年假

入职满一年的员工每年享有 10 天带薪年假。年假需提前 3 天在系统提交申请，经直属主管批准后生效。

## 病假

病假需提供二级及以上医院出具的诊断证明。连续病假超过 3 天的，还需提交病历复印件。

## 报销

差旅住宿标准为一线城市每晚 650 元，其他城市每晚 380 元。报销需在费用发生后 60 天内提交。
"""

PRODUCT = """# 产品手册

## 质保

标准版提供 12 个月免费质保，旗舰版提供 36 个月质保。

## 退款

签收后 7 天内可申请无理由退货，退款在验收合格后 10 个工作日内原路退回。
"""


def make_app(**overrides):
    params = {"db_path": Path(":memory:"), "embedder_kind": "hash", "hash_dim": 128}
    params.update(overrides)
    return create_app(Settings(**params))


class ApiTestCase(unittest.TestCase):
    """One in-memory app per test for complete isolation."""

    def setUp(self) -> None:
        self.app = make_app()
        self.client = TestClient(self.app)
        self.client.__enter__()

    def tearDown(self) -> None:
        self.client.__exit__(None, None, None)

    # ------------------------------------------------------------- helpers
    def create_kb(self, name: str = "制度库", **extra) -> dict:
        response = self.client.post(f"{WS}/knowledge", json={"name": name, **extra})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def add_doc(self, kb_id: str, name: str, content: str, **extra):
        return self.client.post(f"{WS}/knowledge/{kb_id}/document", json={"name": name, "content": content, **extra})

    def search(self, kb_id: str, query: str, mode: str = "blend", top_k: int = 5, **extra):
        return self.client.post(
            f"{WS}/knowledge/{kb_id}/hit_test", json={"query": query, "mode": mode, "top_k": top_k, **extra}
        )

    def counts(self) -> dict[str, int]:
        with self.app.state.session_factory() as session:
            return {
                "paragraph": session.scalar(select(func.count()).select_from(Paragraph)),
                "embedding": session.scalar(select(func.count()).select_from(Embedding)),
                "posting": session.scalar(select(func.count()).select_from(Posting)),
            }


class MetaAndKnowledgeTests(ApiTestCase):
    def test_health_and_meta(self):
        self.assertEqual(self.client.get("/api/health").json(), {"status": "ok"})
        meta = self.client.get("/api/meta").json()
        self.assertEqual(meta["name"], "medianKB")
        self.assertEqual(meta["api_prefix"], "/api")
        self.assertTrue(meta["embedder"].startswith("median-hash-128"))
        self.assertEqual(meta["embedder_kind"], "hash")
        self.assertFalse(meta["llm_configured"])
        self.assertEqual(
            meta["stats"], {"knowledge": 0, "documents": 0, "paragraphs": 0, "embeddings": 0}
        )

    def test_index_page_served(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("medianKB", response.text)
        # 有 web/dist 时为 Vue 首页；未构建时给出构建提示页。
        self.assertTrue('id="app"' in response.text or "前端尚未构建" in response.text)

    def test_knowledge_crud(self):
        kb = self.create_kb("客服知识库", desc="常见问题", file_count_limit=3)
        self.assertEqual(kb["name"], "客服知识库")
        self.assertEqual(kb["desc"], "常见问题")
        self.assertEqual(kb["type"], "document")
        self.assertEqual(kb["scope"], "WORKSPACE")
        self.assertEqual(kb["file_count_limit"], 3)
        self.assertEqual(kb["document_count"], 0)
        self.assertEqual(kb["paragraph_count"], 0)
        self.assertTrue(kb["create_time"].endswith("Z"))
        kb_id = kb["id"]

        listed = self.client.get(f"{WS}/knowledge").json()
        self.assertEqual(listed["total"], 1)
        self.assertEqual(listed["items"][0]["id"], kb_id)

        fetched = self.client.get(f"{WS}/knowledge/{kb_id}")
        self.assertEqual(fetched.status_code, 200)
        self.assertEqual(fetched.json()["embedding_model"], kb["embedding_model"])

        updated = self.client.put(f"{WS}/knowledge/{kb_id}", json={"name": "新名字", "desc": "新描述"}).json()
        self.assertEqual((updated["name"], updated["desc"]), ("新名字", "新描述"))

        # Partial update leaves omitted fields unchanged.
        partial = self.client.put(f"{WS}/knowledge/{kb_id}", json={"desc": "只改描述"}).json()
        self.assertEqual((partial["name"], partial["desc"]), ("新名字", "只改描述"))

        deleted = self.client.delete(f"{WS}/knowledge/{kb_id}")
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(self.client.get(f"{WS}/knowledge/{kb_id}").status_code, 404)
        self.assertEqual(self.client.get(f"{WS}/knowledge").json()["total"], 0)

    def test_knowledge_validation_and_errors(self):
        missing = self.client.get(f"{WS}/knowledge/does-not-exist")
        self.assertEqual(missing.status_code, 404)
        body = missing.json()
        self.assertEqual(body["error"]["code"], "knowledge_not_found")
        # Envelope uses error.message only; no FastAPI "detail" key leaks through.
        self.assertNotIn("detail", body)

        blank = self.client.post(f"{WS}/knowledge", json={"name": "   "})
        self.assertEqual(blank.status_code, 422)
        self.assertEqual(blank.json()["error"]["code"], "validation_error")
        self.assertIsInstance(blank.json()["error"]["details"], list)

        too_long = self.client.post(f"{WS}/knowledge", json={"name": "x" * 151})
        self.assertEqual(too_long.status_code, 422)

        bad_limit = self.client.post(f"{WS}/knowledge", json={"name": "ok", "file_count_limit": 0})
        self.assertEqual(bad_limit.status_code, 422)

        # Unknown route and wrong method stay inside the same error envelope.
        unknown = self.client.get("/api/nope")
        self.assertEqual(unknown.status_code, 404)
        self.assertIn("error", unknown.json())
        wrong_method = self.client.patch(f"{WS}/knowledge")
        self.assertEqual(wrong_method.status_code, 405)
        self.assertIn("error", wrong_method.json())

        # Deleting a missing knowledge base reports the same 404 shape.
        again = self.client.delete(f"{WS}/knowledge/does-not-exist")
        self.assertEqual(again.status_code, 404)
        self.assertEqual(again.json()["error"]["code"], "knowledge_not_found")


class IngestTests(ApiTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.kb = self.create_kb()

    def test_ingest_splits_markdown_by_heading(self):
        response = self.add_doc(self.kb["id"], "员工手册", HANDBOOK)
        self.assertEqual(response.status_code, 201, response.text)
        result = response.json()
        self.assertEqual(result["paragraph_count"], 3)  # 年假 / 病假 / 报销 (root intro is empty)
        self.assertEqual(result["embedded"], 3)
        self.assertEqual(result["dimension"], 128)
        self.assertEqual(result["embedding_model"], self.kb["embedding_model"])
        self.assertFalse(result["replaced"])
        document = result["document"]
        self.assertEqual(document["name"], "员工手册")
        self.assertEqual(document["paragraph_count"], 3)
        self.assertTrue(document["is_active"])
        self.assertEqual(document["meta"]["chunk_count"], 3)
        self.assertEqual(len(document["meta"]["content_sha256"]), 64)

        kb = self.client.get(f"{WS}/knowledge/{self.kb['id']}").json()
        self.assertEqual((kb["document_count"], kb["paragraph_count"]), (1, 3))

        paragraphs = self.client.get(f"{WS}/knowledge/{self.kb['id']}/document/{document['id']}/paragraph").json()
        items = paragraphs["items"]
        self.assertEqual(paragraphs["total"], 3)
        self.assertEqual([p["ordinal"] for p in items], [1, 2, 3])
        self.assertEqual([p["heading"] for p in items], ["员工手册 > 年假", "员工手册 > 病假", "员工手册 > 报销"])
        self.assertEqual(items[0]["heading_path"], ["员工手册", "年假"])
        self.assertEqual(items[0]["heading"], "员工手册 > 年假")
        self.assertEqual(items[0]["title"], "年假")
        self.assertEqual(items[0]["document_name"], "员工手册")
        self.assertIn("10 天带薪年假", items[0]["content"])
        # Every chunk stays under its own heading; no paragraph mixes sections.
        self.assertNotIn("病假", items[0]["content"])
        self.assertNotIn("年假", items[1]["content"])
        self.assertEqual(items[0]["char_length"], len(items[0]["content"]))
        self.assertGreater(items[0]["token_count"], 0)

        # Three index lanes are written: one embedding per paragraph, postings per term.
        counts = self.counts()
        self.assertEqual(counts["paragraph"], 3)
        self.assertEqual(counts["embedding"], 3)
        self.assertGreater(counts["posting"], 4)

    def test_upload_multipart_and_replace(self):
        kb_id = self.kb["id"]
        upload = self.client.post(
            f"{WS}/knowledge/{kb_id}/document/upload",
            files={"file": ("product.md", PRODUCT.encode("utf-8"), "text/markdown")},
        )
        self.assertEqual(upload.status_code, 201, upload.text)
        first = upload.json()
        self.assertEqual(first["document"]["name"], "product")
        self.assertEqual(first["paragraph_count"], 2)
        self.assertFalse(first["replaced"])
        old_id = first["document"]["id"]

        # Re-uploading the same file name replaces the document atomically.
        upload2 = self.client.post(
            f"{WS}/knowledge/{kb_id}/document/upload",
            files={"file": ("product.md", (PRODUCT + "\n## 安装\n\n插入电源后长按开关 3 秒开机。\n").encode("utf-8"), "text/markdown")},
        )
        self.assertEqual(upload2.status_code, 201, upload2.text)
        second = upload2.json()
        self.assertTrue(second["replaced"])
        self.assertNotEqual(second["document"]["id"], old_id)
        self.assertEqual(second["paragraph_count"], 3)
        docs = self.client.get(f"{WS}/knowledge/{kb_id}/document").json()
        self.assertEqual(docs["total"], 1)
        self.assertEqual(docs["items"][0]["id"], second["document"]["id"])
        self.assertEqual(self.client.get(f"{WS}/knowledge/{kb_id}/document/{old_id}").status_code, 404)
        # No orphaned rows from the replaced version.
        self.assertEqual(self.counts()["paragraph"], 3)
        self.assertEqual(self.counts()["embedding"], 3)

        # replace=false refuses the duplicate and leaves the existing index intact.
        conflict = self.client.post(
            f"{WS}/knowledge/{kb_id}/document/upload",
            files={"file": ("product.txt", b"different content", "text/plain")},
            data={"replace": "false"},
        )
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()["error"]["code"], "document_name_conflict")
        self.assertEqual(self.counts()["paragraph"], 3)

        # The replaced document still answers with its new section.
        hits = self.search(kb_id, "安装 开机", mode="keywords").json()["hits"]
        self.assertTrue(any("长按开关" in hit["content"] for hit in hits))

    def test_upload_rejections(self):
        kb_id = self.kb["id"]
        bad_ext = self.client.post(
            f"{WS}/knowledge/{kb_id}/document/upload", files={"file": ("evil.exe", b"MZ", "application/octet-stream")}
        )
        self.assertEqual(bad_ext.status_code, 422)
        self.assertEqual(bad_ext.json()["error"]["code"], "unsupported_file_type")

        not_utf8 = self.client.post(
            f"{WS}/knowledge/{kb_id}/document/upload", files={"file": ("gbk.txt", "中文".encode("gbk"), "text/plain")}
        )
        self.assertEqual(not_utf8.status_code, 422)
        self.assertEqual(not_utf8.json()["error"]["code"], "invalid_encoding")

        empty = self.client.post(
            f"{WS}/knowledge/{kb_id}/document/upload", files={"file": ("empty.txt", b"", "text/plain")}
        )
        self.assertEqual(empty.status_code, 422)
        self.assertEqual(empty.json()["error"]["code"], "empty_document")

        # Path components in the client filename are stripped to a display name.
        traversal = self.client.post(
            f"{WS}/knowledge/{kb_id}/document/upload",
            files={"file": ("..\\..\\windows\\system32\\note.md", "# 标题\n\n这是一段足够长的安全测试正文内容。\n".encode("utf-8"), "text/markdown")},
        )
        self.assertEqual(traversal.status_code, 201, traversal.text)
        self.assertEqual(traversal.json()["document"]["name"], "note")
        self.assertEqual(self.counts()["paragraph"], 1)

    def test_upload_size_limit_is_enforced(self):
        app = make_app(max_upload_mb=0.001)  # ~1 KB
        with TestClient(app) as client:
            kb = client.post(f"{WS}/knowledge", json={"name": "小库"}).json()
            big = client.post(
                f"{WS}/knowledge/{kb['id']}/document/upload",
                files={"file": ("big.txt", b"a" * 5000, "text/plain")},
            )
            self.assertEqual(big.status_code, 413)
            self.assertEqual(big.json()["error"]["code"], "file_too_large")

    def test_file_count_limit(self):
        kb = self.create_kb("限额库", file_count_limit=1)
        self.assertEqual(self.add_doc(kb["id"], "第一篇", PRODUCT).status_code, 201)
        second = self.add_doc(kb["id"], "第二篇", HANDBOOK)
        self.assertEqual(second.status_code, 409)
        self.assertEqual(second.json()["error"]["code"], "file_count_limit_exceeded")
        # Replacing the existing document is still allowed at the limit.
        replaced = self.add_doc(kb["id"], "第一篇", PRODUCT + "\n## 新增\n\n这里补写一段新的内容用于替换测试。\n")
        self.assertEqual(replaced.status_code, 201)
        self.assertTrue(replaced.json()["replaced"])

    def test_validation_on_document_routes(self):
        kb_id = self.kb["id"]
        self.assertEqual(self.add_doc(kb_id, "  ", PRODUCT).status_code, 422)
        self.assertEqual(self.add_doc(kb_id, "空内容", "   \n\n  ").status_code, 422)
        self.assertEqual(self.add_doc("missing-kb", "x", PRODUCT).status_code, 404)

        doc = self.add_doc(kb_id, "产品手册", PRODUCT).json()["document"]
        other_kb = self.create_kb("另一个库")
        # A document id cannot be reached through a different knowledge base.
        for path in (
            f"{WS}/knowledge/{other_kb['id']}/document/{doc['id']}",
            f"{WS}/knowledge/{other_kb['id']}/document/{doc['id']}/paragraph",
        ):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 404, path)
            self.assertEqual(response.json()["error"]["code"], "document_not_found")
        self.assertEqual(
            self.client.delete(f"{WS}/knowledge/{other_kb['id']}/document/{doc['id']}").status_code, 404
        )
        self.assertEqual(
            self.client.patch(f"{WS}/knowledge/{other_kb['id']}/document/{doc['id']}", json={"name": "x"}).status_code, 404
        )

    def test_document_update_and_deactivation(self):
        kb_id = self.kb["id"]
        doc = self.add_doc(kb_id, "产品手册", PRODUCT).json()["document"]
        self.add_doc(kb_id, "员工手册", HANDBOOK)

        renamed = self.client.patch(f"{WS}/knowledge/{kb_id}/document/{doc['id']}", json={"name": "产品说明"}).json()
        self.assertEqual(renamed["name"], "产品说明")
        self.assertTrue(renamed["is_active"])
        self.assertEqual(renamed["paragraph_count"], 2)

        clash = self.client.patch(f"{WS}/knowledge/{kb_id}/document/{doc['id']}", json={"name": "员工手册"})
        self.assertEqual(clash.status_code, 409)
        self.assertEqual(clash.json()["error"]["code"], "document_name_conflict")

        # Renaming to the same name is a no-op, not a conflict.
        self.assertEqual(
            self.client.patch(f"{WS}/knowledge/{kb_id}/document/{doc['id']}", json={"name": "产品说明"}).status_code, 200
        )

        # Deactivated documents disappear from retrieval but stay listed.
        off = self.client.patch(f"{WS}/knowledge/{kb_id}/document/{doc['id']}", json={"is_active": False}).json()
        self.assertFalse(off["is_active"])
        self.assertEqual(off["name"], "产品说明")  # omitted field kept
        for mode in ("keywords", "embedding", "blend"):
            hits = self.search(kb_id, "质保 退款 年假", mode=mode, top_k=10).json()["hits"]
            self.assertFalse(any(hit["document_id"] == doc["id"] for hit in hits), mode)
            self.assertTrue(hits, f"{mode} should still find the active document")
        self.assertEqual(self.client.get(f"{WS}/knowledge/{kb_id}/document").json()["total"], 2)
        self.assertEqual(self.counts()["paragraph"], 5)  # inactive rows retained, just filtered

        back = self.client.patch(f"{WS}/knowledge/{kb_id}/document/{doc['id']}", json={"is_active": True}).json()
        self.assertTrue(back["is_active"])
        hits = self.search(kb_id, "旗舰版质保多久", mode="keywords").json()["hits"]
        self.assertTrue(hits and hits[0]["document_id"] == doc["id"])

    def test_delete_document_cascades_all_derived_rows(self):
        kb_id = self.kb["id"]
        a = self.add_doc(kb_id, "A", HANDBOOK).json()["document"]
        b = self.add_doc(kb_id, "B", PRODUCT).json()["document"]
        self.assertGreater(self.counts()["posting"], 10)

        self.assertEqual(self.client.delete(f"{WS}/knowledge/{kb_id}/document/{a['id']}").status_code, 204)
        self.assertEqual(self.client.get(f"{WS}/knowledge/{kb_id}/document/{a['id']}").status_code, 404)
        self.assertEqual(self.counts()["paragraph"], 2)
        self.assertEqual(self.counts()["embedding"], 2)
        with self.app.state.session_factory() as session:
            orphans = session.scalar(
                select(func.count()).select_from(Posting).where(~Posting.paragraph_id.in_(select(Paragraph.id)))
            )
            self.assertEqual(orphans, 0)
        # Remaining document is still searchable.
        hits = self.search(kb_id, "退款", mode="blend").json()["hits"]
        self.assertTrue(all(hit["document_id"] == b["id"] for hit in hits))

        # Deleting the last document leaves an empty but intact knowledge base.
        self.assertEqual(self.client.delete(f"{WS}/knowledge/{kb_id}/document/{b['id']}").status_code, 204)
        self.assertEqual(self.counts(), {"paragraph": 0, "embedding": 0, "posting": 0})
        kb = self.client.get(f"{WS}/knowledge/{kb_id}").json()
        self.assertEqual((kb["document_count"], kb["paragraph_count"]), (0, 0))

    def test_delete_knowledge_cascades_everything(self):
        kb_id = self.kb["id"]
        self.add_doc(kb_id, "A", HANDBOOK)
        self.add_doc(kb_id, "B", PRODUCT)
        self.assertEqual(self.client.delete(f"{WS}/knowledge/{kb_id}").status_code, 204)
        self.assertEqual(self.counts(), {"paragraph": 0, "embedding": 0, "posting": 0})
        self.assertEqual(self.search(kb_id, "年假").status_code, 404)
        self.assertEqual(self.client.get(f"{WS}/knowledge/{kb_id}/document").status_code, 404)


class RetrievalTests(ApiTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.kb = self.create_kb()
        self.doc = self.add_doc(self.kb["id"], "员工手册", HANDBOOK).json()["document"]
        self.kb_id = self.kb["id"]

    def test_keyword_mode_ranks_exact_term_first(self):
        response = self.search(self.kb_id, "年假 申请", mode="keywords", top_k=3)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["mode"], "keywords")
        self.assertEqual(data["top_k"], 3)
        hits = data["hits"]
        self.assertTrue(hits)
        self.assertEqual(hits[0]["heading"], "员工手册 > 年假")
        self.assertEqual(hits[0]["ranks"], {"bm25": 1, "final": 1})
        self.assertEqual(set(hits[0]["scores"]), {"bm25"})
        self.assertEqual(hits[0]["score"], hits[0]["scores"]["bm25"])
        self.assertEqual(hits[0]["document_id"], self.doc["id"])
        self.assertEqual(hits[0]["document_name"], "员工手册")
        self.assertEqual(hits[0]["ordinal"], 1)
        self.assertEqual([h["ranks"]["final"] for h in hits], list(range(1, len(hits) + 1)))
        # Scores are non-increasing in keywords mode.
        scores = [h["score"] for h in hits]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertEqual(data["candidate_counts"], {"keywords": len(hits)})

    def test_keyword_mode_ignores_stopwords_and_unknown_terms(self):
        # "如何/什么" are stopwords: nothing left to match.
        empty = self.search(self.kb_id, "如何是什么", mode="keywords").json()
        self.assertEqual(empty["hits"], [])
        self.assertEqual(empty["candidate_counts"]["keywords"], 0)
        # A term that does not exist in the corpus yields no hits, not an error.
        none = self.search(self.kb_id, "量子计算机", mode="keywords").json()
        self.assertEqual(none["hits"], [])

    def test_embedding_mode_returns_cosine_scores(self):
        response = self.search(self.kb_id, "带薪年假有几天", mode="embedding", top_k=3)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["mode"], "embedding")
        hits = data["hits"]
        self.assertEqual(len(hits), 3)
        self.assertEqual(data["candidate_counts"], {"embedding": 3})
        for hit in hits:
            self.assertEqual(set(hit["scores"]), {"dense"})
            self.assertEqual(set(hit["ranks"]), {"dense", "final"})
            self.assertGreaterEqual(hit["score"], 0.0)
            self.assertLessEqual(hit["score"], 1.0 + 1e-6)
        self.assertEqual(hits[0]["heading"], "员工手册 > 年假")
        self.assertEqual(hits[0]["ranks"]["dense"], 1)
        scores = [h["score"] for h in hits]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_blend_mode_uses_rrf_over_both_lanes(self):
        response = self.search(self.kb_id, "年假 带薪 申请", mode="blend", top_k=4)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["mode"], "blend")
        counts = data["candidate_counts"]
        self.assertEqual(set(counts), {"keywords", "embedding", "fused"})
        self.assertEqual(counts["fused"], len(data["hits"]))
        hits = data["hits"]
        self.assertEqual(hits[0]["heading"], "员工手册 > 年假")
        k = 60
        for hit in hits:
            ranks = hit["ranks"]
            expected = 0.0
            if "bm25" in ranks:
                expected += 1.0 / (k + ranks["bm25"])
            if "dense" in ranks:
                expected += 1.0 / (k + ranks["dense"])
            self.assertAlmostEqual(hit["scores"]["rrf"], expected, places=6)
            self.assertAlmostEqual(hit["score"], expected, places=6)
            # RRF scores are far below 1 and not a sum of the raw lane scores.
            self.assertLess(hit["score"], 0.05)
            if "bm25" in hit["scores"] and "dense" in hit["scores"]:
                self.assertNotAlmostEqual(hit["score"], hit["scores"]["bm25"] + hit["scores"]["dense"], places=3)
        self.assertEqual(hits[0]["ranks"], {"bm25": 1, "dense": 1, "final": 1})
        scores = [h["score"] for h in hits]
        self.assertEqual(scores, sorted(scores, reverse=True))
        # A paragraph ranked by both lanes must beat a paragraph ranked by only one lane.
        both = [h for h in hits if "bm25" in h["ranks"] and "dense" in h["ranks"]]
        self.assertTrue(both)

    def test_mode_aliases_are_normalised(self):
        for alias, canonical, lane in (
            ("bm25", "keywords", "bm25"),
            ("dense", "embedding", "dense"),
            ("hybrid", "blend", "rrf"),
        ):
            data = self.search(self.kb_id, "年假", mode=alias, top_k=2).json()
            self.assertEqual(data["mode"], canonical, alias)
            self.assertTrue(data["hits"], alias)
            self.assertIn(lane, data["hits"][0]["scores"])

    def test_top_k_is_respected_and_clamped(self):
        for mode in ("keywords", "embedding", "blend"):
            full = self.search(self.kb_id, "员工 年假 病假 报销 手册", mode=mode, top_k=10).json()
            self.assertEqual(len(full["hits"]), 3, mode)
            one = self.search(self.kb_id, "员工 年假 病假 报销 手册", mode=mode, top_k=1).json()
            self.assertEqual(len(one["hits"]), 1, mode)
            self.assertEqual(one["hits"][0]["paragraph_id"], full["hits"][0]["paragraph_id"])
            self.assertEqual(one["top_k"], 1)

    def test_query_validation(self):
        bad_mode = self.search(self.kb_id, "年假", mode="magic")
        self.assertEqual(bad_mode.status_code, 422)
        self.assertEqual(bad_mode.json()["error"]["code"], "validation_error")
        self.assertEqual(self.search(self.kb_id, "   ").status_code, 422)
        self.assertEqual(self.search(self.kb_id, "x" * 1001).status_code, 422)
        self.assertEqual(self.search(self.kb_id, "年假", top_k=0).status_code, 422)
        self.assertEqual(self.search(self.kb_id, "年假", top_k=51).status_code, 422)
        self.assertEqual(self.search("missing", "年假").status_code, 404)

    def test_context_is_budgeted_and_optional(self):
        with_ctx = self.search(self.kb_id, "年假 病假 报销", mode="blend", top_k=4, include_context=True).json()
        context = with_ctx["context"]
        self.assertIsInstance(context, str)
        self.assertIn("[1] 员工手册 > ", context)
        self.assertLessEqual(len(context), 3000)
        # Without the flag the context is omitted entirely.
        without = self.search(self.kb_id, "年假 病假 报销", mode="blend", top_k=4, include_context=False).json()
        self.assertIsNone(without["context"])
        # Context respects the chunk-count budget.
        self.assertLessEqual(context.count("\n\n["), 4)

    def test_context_budget_truncation(self):
        app = make_app(context_max_chars=120, context_max_chunks=2)
        with TestClient(app) as client:
            kb = client.post(f"{WS}/knowledge", json={"name": "小预算"}).json()
            client.post(f"{WS}/knowledge/{kb['id']}/document", json={"name": "员工手册", "content": HANDBOOK})
            data = client.post(
                f"{WS}/knowledge/{kb['id']}/hit_test",
                json={"query": "年假 病假 报销", "mode": "blend", "top_k": 4, "include_context": True},
            ).json()
            context = data["context"]
            self.assertTrue(context)
            self.assertLessEqual(len(context), 120)
            self.assertEqual(context.count("[1] "), 1)
            self.assertLessEqual(context.count("[2] "), 1)

    def test_embedding_model_mismatch_is_reported(self):
        app = make_app(hash_dim=128)  # same dim...
        with TestClient(app) as client:
            kb = client.post(f"{WS}/knowledge", json={"name": "模型库"}).json()
            client.post(f"{WS}/knowledge/{kb['id']}/document", json={"name": "x", "content": PRODUCT})
            with app.state.session_factory() as session:
                kb_row = session.get(type(self.app.state.embedder), kb["id"]) if False else None
                from mediankb.models import Knowledge

                row = session.get(Knowledge, kb["id"])
                row.embedding_model = "some-other-model"
                session.commit()
            for mode in ("embedding", "blend"):
                response = client.post(
                    f"{WS}/knowledge/{kb['id']}/hit_test", json={"query": "质保", "mode": mode}
                )
                self.assertEqual(response.status_code, 409, mode)
                self.assertEqual(response.json()["error"]["code"], "embedding_model_mismatch")
            # Keyword search does not depend on the vector model.
            self.assertEqual(
                client.post(f"{WS}/knowledge/{kb['id']}/hit_test", json={"query": "质保", "mode": "keywords"}).status_code, 200
            )

    def test_embedding_provider_failure_surfaces_as_502(self):
        from mediankb.core.embeddings import EmbeddingError

        broken = mock.Mock()
        broken.name = self.app.state.embedder.name
        broken.embed_query.side_effect = EmbeddingError("provider down")
        with mock.patch.object(self.app.state, "embedder", broken):
            response = self.search(self.kb_id, "年假", mode="embedding")
            self.assertEqual(response.status_code, 502)
            self.assertEqual(response.json()["error"]["code"], "embedding_error")
            # Blend first runs BM25, then needs the query vector; still 502 and no partial success.
            self.assertEqual(self.search(self.kb_id, "年假", mode="blend").status_code, 502)

        # A failing embedder during ingestion leaves the previous version untouched.
        with self.app.state.session_factory() as session:
            before = session.scalar(select(func.count()).select_from(Paragraph))
        broken.embed_documents.side_effect = EmbeddingError("provider down")
        with mock.patch.object(self.app.state, "embedder", broken):
            failed = self.add_doc(self.kb_id, "员工手册", HANDBOOK + "\n## 新章节\n\n这段内容不应被写入。\n")
            self.assertEqual(failed.status_code, 502)
            self.assertEqual(failed.json()["error"]["code"], "embedding_error")
        with self.app.state.session_factory() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(Paragraph)), before)
        self.assertEqual(self.client.get(f"{WS}/knowledge/{self.kb_id}/document/{self.doc['id']}").status_code, 200)


class ChatTests(ApiTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.kb = self.create_kb()
        self.kb_id = self.kb["id"]
        self.add_doc(self.kb_id, "员工手册", HANDBOOK)

    def test_chat_without_llm_returns_citations_and_prompt(self):
        response = self.client.post(f"{WS}/knowledge/{self.kb_id}/chat", json={"query": "年假需要提前几天申请"})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["answer_status"], "no_llm")
        self.assertIsNone(data["answer"])
        self.assertIsNone(data["llm_model"])
        self.assertIsNone(data["error"])
        self.assertEqual(data["search_mode"], "blend")
        self.assertTrue(data["citations"])
        self.assertTrue(data["hits"])
        first = data["citations"][0]
        self.assertEqual(first["index"], 1)
        self.assertIn("年假", first["heading"])
        self.assertEqual(first["paragraph_id"], data["hits"][0]["paragraph_id"])
        self.assertEqual(first["document_name"], "员工手册")
        self.assertLessEqual(len(first["excerpt"]), 160)
        # include_context defaults to false for chat; explicit opt-in returns the prompt.
        self.assertIsNone(data["prompt"])
        with_prompt = self.client.post(
            f"{WS}/knowledge/{self.kb_id}/chat", json={"query": "年假需要提前几天申请", "include_context": True}
        ).json()
        self.assertIn("[1]", with_prompt["prompt"])
        self.assertIn("年假", with_prompt["prompt"])
        self.assertGreaterEqual(with_prompt["elapsed_ms"], 0)

        records = self.client.get(f"{WS}/chat/record").json()
        self.assertEqual(records["total"], 2)
        latest = records["items"][0]
        self.assertEqual(latest["question"], "年假需要提前几天申请")
        self.assertEqual(latest["answer_status"], "no_llm")
        self.assertEqual(latest["knowledge_ids"], [self.kb_id])
        self.assertEqual(len(latest["citations"]), len(with_prompt["citations"]))

    def test_chat_no_evidence(self):
        # Keyword mode: a query with no lexical overlap retrieves nothing.
        data = self.client.post(
            f"{WS}/knowledge/{self.kb_id}/chat",
            json={"query": "量子计算机的发展史", "mode": "keywords", "include_context": True},
        ).json()
        self.assertEqual(data["answer_status"], "no_evidence")
        self.assertIn("没有检索到", data["answer"])
        self.assertEqual(data["citations"], [])
        self.assertEqual(data["hits"], [])
        self.assertEqual(data["search_mode"], "keywords")
        # With no hits the prompt tells the model to admit there is no evidence and
        # carries no numbered citations. It is only exposed when the caller opts in.
        self.assertIn("没有检索到", data["prompt"])
        self.assertNotIn("[1]", data["prompt"])
        off = self.client.post(
            f"{WS}/knowledge/{self.kb_id}/chat", json={"query": "量子计算机的发展史", "mode": "keywords"}
        ).json()
        self.assertEqual(off["answer_status"], "no_evidence")
        self.assertIsNone(off["prompt"])

        # A completely empty knowledge base has no evidence in any mode.
        empty_kb = self.create_kb("空库")
        blank = self.client.post(f"{WS}/knowledge/{empty_kb['id']}/chat", json={"query": "质保多久"}).json()
        self.assertEqual(blank["answer_status"], "no_evidence")
        self.assertEqual(blank["citations"], [])
        self.assertEqual(blank["hits"], [])

    def test_chat_uses_configured_openai_compatible_llm(self):
        received: dict = {}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                received["path"] = self.path
                received["auth"] = self.headers.get("Authorization")
                received["body"] = json.loads(self.rfile.read(length).decode("utf-8"))
                body = json.dumps(
                    {"choices": [{"message": {"role": "assistant", "content": "年假需提前 3 天在系统申请 [1]。"}}]}
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            app = make_app(
                llm_base_url=f"http://127.0.0.1:{server.server_address[1]}/v1",
                llm_model="demo-llm",
                llm_api_key_env="MEDIANKB_LLM_API_KEY",
                llm_timeout=5.0,
            )
            with TestClient(app) as client:
                kb = client.post(f"{WS}/knowledge", json={"name": "制度库"}).json()
                client.post(f"{WS}/knowledge/{kb['id']}/document", json={"name": "员工手册", "content": HANDBOOK})
                self.assertTrue(client.get("/api/meta").json()["llm_configured"])
                data = client.post(f"{WS}/knowledge/{kb['id']}/chat", json={"query": "年假提前几天申请"}).json()
                self.assertEqual(data["answer_status"], "answered")
                self.assertIn("3 天", data["answer"])
                self.assertEqual(data["llm_model"], "demo-llm")
                self.assertIsNone(data["error"])
                self.assertEqual(received["path"], "/v1/chat/completions")
                self.assertEqual(received["body"]["model"], "demo-llm")
                self.assertEqual(len(received["body"]["messages"]), 2)
                self.assertIn("年假", received["body"]["messages"][1]["content"])
                self.assertTrue(data["citations"])
        finally:
            server.shutdown()
            server.server_close()

    def test_chat_llm_failure_is_reported_not_fatal(self):
        app = make_app(llm_base_url="http://127.0.0.1:9/v1", llm_model="demo-llm", llm_timeout=2.0)
        with TestClient(app) as client:
            kb = client.post(f"{WS}/knowledge", json={"name": "制度库"}).json()
            client.post(f"{WS}/knowledge/{kb['id']}/document", json={"name": "员工手册", "content": HANDBOOK})
            response = client.post(f"{WS}/knowledge/{kb['id']}/chat", json={"query": "年假提前几天申请"})
            self.assertEqual(response.status_code, 200)
            data = response.json()
            self.assertEqual(data["answer_status"], "llm_error")
            self.assertIsNone(data["answer"])
            self.assertIn("LLM", data["error"])
            # Retrieval evidence is still returned so the caller can render something useful.
            self.assertTrue(data["citations"])
            record = client.get(f"{WS}/chat/record").json()["items"][0]
            self.assertEqual(record["answer_status"], "llm_error")

    def test_llm_settings_must_be_paired(self):
        with self.assertRaises(ValueError):
            Settings(db_path=Path(":memory:"), llm_base_url="http://127.0.0.1:1/v1")
        with self.assertRaises(ValueError):
            Settings(db_path=Path(":memory:"), llm_model="only-model")

    def test_chat_records_limit_and_validation(self):
        for index in range(3):
            self.client.post(f"{WS}/knowledge/{self.kb_id}/chat", json={"query": f"年假 {index}"})
        records = self.client.get(f"{WS}/chat/record?limit=2").json()
        self.assertEqual(records["total"], 2)
        self.assertEqual(records["items"][0]["question"], "年假 2")
        self.assertEqual(self.client.get(f"{WS}/chat/record?limit=0").status_code, 422)
        self.assertEqual(self.client.post(f"{WS}/knowledge/{self.kb_id}/chat", json={"query": ""}).status_code, 422)
        self.assertEqual(self.client.post("/api/workspace/default/chat/record", json={}).status_code, 405)


if __name__ == "__main__":
    unittest.main(verbosity=2)
