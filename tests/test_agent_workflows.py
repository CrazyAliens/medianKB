"""Advanced-agent workflow canvas tests (app_type=agent)."""

from __future__ import annotations

import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from mediankb import create_app
from mediankb.config import Settings


def make_app():
    return create_app(Settings(db_path=Path(":memory:"), embedder_kind="hash", hash_dim=128))


def nodes_def():
    return {
        "nodes": [
            {"id": "base-1", "type": "base", "position": {"x": 60, "y": 60}, "data": {"name": "测试助手"}},
            {"id": "start", "type": "start", "position": {"x": 60, "y": 360}, "data": {}},
            {"id": "kb-search-1", "type": "kb_search", "position": {"x": 360, "y": 300}, "data": {"top_k": 5}},
        ],
        "edges": [
            {"id": "e1", "source": "start", "target": "kb-search-1"},
        ],
        "viewport": {"x": 10, "y": 20, "zoom": 1},
        "default_models": {"llm": "cfg-llm", "tts": "cfg-tts"},
    }


class AgentWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(make_app())
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def create(self, app_type="agent"):
        return self.client.post("/api/apps", json={"name": "高级助手", "app_type": app_type})

    def test_get_save_roundtrip_and_delete(self):
        app_id = self.create().json()["id"]
        empty = self.client.get(f"/api/apps/{app_id}/workflow")
        self.assertEqual(empty.status_code, 200, empty.text)
        self.assertIsNone(empty.json()["definition"])

        saved = self.client.put(f"/api/apps/{app_id}/workflow", json=nodes_def())
        self.assertEqual(saved.status_code, 200, saved.text)
        data = saved.json()
        self.assertEqual(data["app_id"], app_id)
        self.assertIsNotNone(data["update_time"])
        self.assertEqual([n["id"] for n in data["definition"]["nodes"]], ["base-1", "start", "kb-search-1"])
        self.assertEqual(data["definition"]["viewport"], {"x": 10.0, "y": 20.0, "zoom": 1.0})
        self.assertEqual(data["definition"]["default_models"], {"llm": "cfg-llm", "tts": "cfg-tts"})

        fetched = self.client.get(f"/api/apps/{app_id}/workflow").json()
        self.assertEqual(fetched["definition"]["edges"], [{"id": "e1", "source": "start", "target": "kb-search-1"}])

        self.assertEqual(self.client.delete(f"/api/apps/{app_id}").status_code, 204)
        self.assertEqual(self.client.get(f"/api/apps/{app_id}/workflow").status_code, 404)

    def test_validation_errors(self):
        app_id = self.create().json()["id"]
        cases = [
            {"nodes": [], "edges": []},
            {"nodes": [{"id": "n1", "type": "start", "position": {"x": 0, "y": 0}}, {"id": "n1", "type": "end", "position": {"x": 1, "y": 1}}]},
            {"nodes": [{"id": "n1", "type": "start", "position": {"x": 0, "y": 0}}], "edges": [{"id": "e1", "source": "n1", "target": "missing"}]},
            {"nodes": [{"id": "n1", "type": "start", "position": {"x": 0, "y": 0}}], "edges": [{"id": "e1", "source": "n1", "target": "n1"}]},
            {"nodes": [{"id": "n1", "type": "start", "position": {"x": "left", "y": 0}}]},
            {"nodes": [{"id": "n1", "type": "start", "position": {"x": 0, "y": 0}}], "default_models": {"bogus": "cfg"}},
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                res = self.client.put(f"/api/apps/{app_id}/workflow", json=payload)
                self.assertEqual(res.status_code, 422, res.text)
                self.assertEqual(res.json()["error"]["code"], "invalid_agent_workflow")
        # A non-object body is rejected by Pydantic before reaching the service.
        self.assertEqual(self.client.put(f"/api/apps/{app_id}/workflow", json="not-a-dict").status_code, 422)
        self.assertEqual(
            self.client.put(f"/api/apps/{app_id}/workflow", json={"nodes": [{"id": "n1", "type": "start", "position": {"x": 0, "y": 0}}], "default_models": "llm"}).status_code,
            422,
        )

    def test_only_advanced_apps_have_workflow(self):
        app_id = self.create(app_type="simple").json()["id"]
        self.assertEqual(self.client.get(f"/api/apps/{app_id}/workflow").status_code, 422)
        res = self.client.put(f"/api/apps/{app_id}/workflow", json=nodes_def())
        self.assertEqual(res.status_code, 422)
        self.assertEqual(res.json()["error"]["code"], "agent_not_advanced")
        self.assertEqual(self.client.get("/api/apps/no-such-app/workflow").status_code, 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
