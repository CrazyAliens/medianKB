"""Regression tests for the v0.12.0 audit fixes (deletion cleanup, null PATCH,
admin token, mixed-KB embedding models, query normalization, ingest bounds)."""

from __future__ import annotations

import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from mediankb import create_app
from mediankb.config import Settings
from mediankb.errors import ServiceError
from mediankb.models import Knowledge, ToolConfig
from mediankb.services.retrieval import embed_query

WS = "/api/workspace/default"


def make_app(**overrides):
    params = {"db_path": Path(":memory:"), "embedder_kind": "hash", "hash_dim": 128}
    params.update(overrides)
    return create_app(Settings(**params))


class AuditFixTests(unittest.TestCase):
    def setUp(self):
        self.app = make_app()
        self.client = TestClient(self.app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def create_agent(self, **extra):
        payload = {"name": "测试智能体", "app_type": "simple", "mode": "blend", "top_k": 5}
        payload.update(extra)
        r = self.client.post("/api/apps", json=payload)
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    # ---------------------------------------------------------------- #3 null PATCH
    def test_app_patch_rejects_explicit_nulls_and_invalid_mode(self):
        aid = self.create_agent()["id"]
        for field in ("name", "top_k", "mode", "enabled", "published", "description", "icon", "app_type"):
            with self.subTest(field=field):
                r = self.client.patch(f"/api/apps/{aid}", json={field: None})
                self.assertEqual(r.status_code, 422, r.text)
                self.assertEqual(r.json()["error"]["code"], "validation_error")
        self.assertEqual(self.client.patch(f"/api/apps/{aid}", json={"name": "   "}).status_code, 422)
        self.assertEqual(self.client.patch(f"/api/apps/{aid}", json={"mode": "not-a-mode"}).status_code, 422)
        r = self.client.patch(f"/api/apps/{aid}", json={"mode": "hybrid"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["mode"], "blend")
        # null on the two columns with "unlink" semantics is still allowed
        self.assertEqual(self.client.patch(f"/api/apps/{aid}", json={"knowledge_id": None}).status_code, 200)
        self.assertEqual(self.client.patch(f"/api/apps/{aid}", json={"folder_id": None}).status_code, 200)

    # --------------------------------------------------- #2 dangling references
    def test_delete_cleans_references_in_other_agents(self):
        kb = self.client.post(f"{WS}/knowledge", json={"name": "制度库"}).json()
        tool = self.client.post(
            "/api/tools", json={"name": "技能A", "tool_type": "skills", "config": {"instructions": "do x"}}
        ).json()
        target = self.create_agent(name="被引用的智能体")
        holder = self.create_agent(
            name="引用者",
            knowledge_id=kb["id"],
            settings={"skill_ids": [tool["id"]], "agent_ids": [target["id"]]},
        )
        hid = holder["id"]
        self.assertEqual(holder["settings"]["knowledge_ids"], [kb["id"]])
        self.assertEqual(holder["settings"]["skill_ids"], [tool["id"]])
        self.assertEqual(holder["settings"]["agent_ids"], [target["id"]])

        self.assertEqual(self.client.delete(f"{WS}/knowledge/{kb['id']}").status_code, 204)
        after = self.client.get(f"/api/apps/{hid}").json()
        self.assertIsNone(after["knowledge_id"])
        self.assertEqual(after["settings"]["knowledge_ids"], [])

        self.assertEqual(self.client.delete(f"/api/tools/{tool['id']}").status_code, 204)
        self.assertEqual(self.client.get(f"/api/apps/{hid}").json()["settings"]["skill_ids"], [])

        self.assertEqual(self.client.delete(f"/api/apps/{target['id']}").status_code, 204)
        self.assertEqual(self.client.get(f"/api/apps/{hid}").json()["settings"]["agent_ids"], [])

        # saving settings still works after all referenced objects were deleted
        r = self.client.patch(f"/api/apps/{hid}", json={"settings": {"history_count": 2}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["settings"]["history_count"], 2)

    def test_delete_model_config_clears_agent_model_choice(self):
        cfg = self.client.post(
            "/api/model-configs",
            json={
                "name": "临时LLM", "category": "llm", "provider": "custom",
                "model_name": "demo", "api_url": "http://127.0.0.1:1/v1",
            },
        )
        self.assertEqual(cfg.status_code, 201, cfg.text)
        cid = cfg.json()["id"]
        holder = self.create_agent(settings={"model_config_id": cid})
        self.assertEqual(holder["settings"]["model_config_id"], cid)
        self.assertEqual(self.client.delete(f"/api/model-configs/{cid}").status_code, 204)
        after = self.client.get(f"/api/apps/{holder['id']}").json()
        self.assertEqual(after["settings"]["model_config_id"], "")
        self.assertEqual(
            self.client.patch(f"/api/apps/{holder['id']}", json={"settings": {"history_count": 1}}).status_code, 200
        )

    # ----------------------------------------- #4 mixed embedding models in KBs
    def test_agent_rejects_linked_kbs_with_different_embedding_models(self):
        kb1 = self.client.post(f"{WS}/knowledge", json={"name": "库1"}).json()
        kb2 = self.client.post(f"{WS}/knowledge", json={"name": "库2"}).json()
        with self.app.state.session_factory() as session:
            session.get(Knowledge, kb1["id"]).embedding_model = "model-a"
            session.get(Knowledge, kb2["id"]).embedding_model = "model-b"
            session.commit()
        r = self.client.post(
            "/api/apps",
            json={"name": "多库", "app_type": "simple", "settings": {"knowledge_ids": [kb1["id"], kb2["id"]]}},
        )
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["error"]["code"], "agent_kb_model_mismatch")
        holder = self.create_agent(knowledge_id=kb1["id"])
        r = self.client.patch(
            f"/api/apps/{holder['id']}", json={"settings": {"knowledge_ids": [kb1["id"], kb2["id"]]}}
        )
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["error"]["code"], "agent_kb_model_mismatch")
        # same model on both is fine
        with self.app.state.session_factory() as session:
            session.get(Knowledge, kb2["id"]).embedding_model = "model-a"
            session.commit()
        r = self.client.patch(
            f"/api/apps/{holder['id']}", json={"settings": {"knowledge_ids": [kb1["id"], kb2["id"]]}}
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["settings"]["knowledge_ids"], [kb1["id"], kb2["id"]])

    # ------------------------------------------------- #6 ingest bounds / precheck
    def test_json_text_respects_size_limit(self):
        small = make_app(max_upload_mb=0.001)
        with TestClient(small) as client:
            kb = client.post(f"{WS}/knowledge", json={"name": "小库"}).json()
            r = client.post(
                f"{WS}/knowledge/{kb['id']}/document",
                json={"name": "大文本", "content": "x" * 2000},
            )
            self.assertEqual(r.status_code, 413, r.text)
            self.assertEqual(r.json()["error"]["code"], "file_too_large")

    def test_prechecks_run_before_embedding(self):
        kb = self.client.post(f"{WS}/knowledge", json={"name": "库"}).json()
        self.client.post(f"{WS}/knowledge/{kb['id']}/document", json={"name": "已有", "content": "年假 10 天，需提前申请。"})

        class CountingEmbedder:
            name = "counting-embed@test"

            def __init__(self):
                self.calls = 0

            def embed_documents(self, texts):
                self.calls += 1
                return [[1.0] * 128 for _ in texts]

            def embed_query(self, text):
                self.calls += 1
                return [1.0] * 128

        counter = CountingEmbedder()
        self.app.state.embedder = counter
        r = self.client.post(
            f"{WS}/knowledge/{kb['id']}/document",
            json={"name": "已有", "content": "更新内容", "replace": False},
        )
        self.assertEqual(r.status_code, 409, r.text)
        r = self.client.post(
            f"{WS}/knowledge/nope/document",
            json={"name": "x", "content": "更新内容"},
        )
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(counter.calls, 0)

    # ---------------------------------------------------- #5 query normalization
    def test_embed_query_normalizes_non_unit_vectors(self):
        class NonUnitEmbedder:
            def embed_query(self, text):
                return [10.0, 0.0]

        self.assertEqual(embed_query(NonUnitEmbedder(), "q"), [1.0, 0.0])

        class ZeroEmbedder:
            def embed_query(self, text):
                return [0.0, 0.0]

        with self.assertRaises(ServiceError) as ctx:
            embed_query(ZeroEmbedder(), "q")
        self.assertEqual(ctx.exception.code, "embedding_error")


class AdminTokenTests(unittest.TestCase):
    def setUp(self):
        self.app = make_app(admin_token="s3cret-token")
        self.client = TestClient(self.app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def test_token_guard(self):
        self.assertEqual(self.client.get("/api/health").status_code, 200)
        self.assertEqual(self.client.get("/api/meta").status_code, 200)
        r = self.client.get("/api/apps")
        self.assertEqual(r.status_code, 401, r.text)
        self.assertEqual(r.json()["error"]["code"], "admin_token_required")
        bad = self.client.get("/api/apps", headers={"X-Admin-Token": "wrong"})
        self.assertEqual(bad.status_code, 401)
        self.assertEqual(self.client.get("/api/apps", headers={"X-Admin-Token": "s3cret-token"}).status_code, 200)
        self.assertEqual(
            self.client.get("/api/apps", headers={"Authorization": "Bearer s3cret-token"}).status_code, 200
        )
        self.assertEqual(self.client.post("/api/apps", json={"name": "x", "app_type": "simple"}).status_code, 401)
        created = self.client.post(
            "/api/apps",
            json={"name": "x", "app_type": "simple"},
            headers={"X-Admin-Token": "s3cret-token"},
        )
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(self.client.get("/api/health").status_code, 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
