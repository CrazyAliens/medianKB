"""Studio app CRUD tests (Dify-like cards)."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from mediankb import create_app
from mediankb.config import Settings

WS = "/api/workspace/default"


def make_app():
    return create_app(Settings(db_path=Path(":memory:"), embedder_kind="hash", hash_dim=128))


class AppApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(make_app())
        self.client.__enter__()
        self.kb = self.client.post(f"{WS}/knowledge", json={"name": "制度库"}).json()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def create(self, **extra):
        payload = {
            "name": "HR 助手",
            "description": "回答员工手册问题",
            "icon": "✦",
            "app_type": "chat",
            "knowledge_id": self.kb["id"],
            "mode": "blend",
            "top_k": 5,
        }
        payload.update(extra)
        return self.client.post("/api/apps", json=payload)

    def test_create_list_get_and_delete(self):
        created = self.create()
        self.assertEqual(created.status_code, 201, created.text)
        app_id = created.json()["id"]
        self.assertEqual(created.json()["knowledge_name"], "制度库")

        listed = self.client.get("/api/apps").json()
        self.assertEqual(listed["total"], 1)
        self.assertEqual(listed["items"][0]["name"], "HR 助手")

        fetched = self.client.get(f"/api/apps/{app_id}").json()
        self.assertEqual(fetched["mode"], "blend")

        self.assertEqual(self.client.delete(f"/api/apps/{app_id}").status_code, 204)
        self.assertEqual(self.client.get("/api/apps").json()["total"], 0)
        self.assertEqual(self.client.get(f"/api/apps/{app_id}").status_code, 404)

    def test_patch_app(self):
        app_id = self.create().json()["id"]
        updated = self.client.patch(
            f"/api/apps/{app_id}", json={"name": "新员工助手", "top_k": 8, "enabled": False}
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        data = updated.json()
        self.assertEqual(data["name"], "新员工助手")
        self.assertEqual(data["top_k"], 8)
        self.assertFalse(data["enabled"])

    def test_patch_can_unbind_knowledge(self):
        app_id = self.create().json()["id"]
        updated = self.client.patch(f"/api/apps/{app_id}", json={"knowledge_id": None}).json()
        self.assertIsNone(updated["knowledge_id"])
        self.assertIsNone(updated["knowledge_name"])

    def test_invalid_type_and_unknown_knowledge(self):
        response = self.create(app_type="unknown")
        self.assertEqual(response.status_code, 422)
        response = self.create(knowledge_id="not-a-kb")
        self.assertEqual(response.status_code, 404)

    def test_blank_name_rejected(self):
        response = self.create(name="   ")
        self.assertEqual(response.status_code, 422)

    def test_create_without_knowledge_is_allowed(self):
        response = self.create(knowledge_id=None)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertIsNone(response.json()["knowledge_name"])

    def test_response_is_json_serializable(self):
        self.create()
        self.assertTrue(json.dumps(self.client.get("/api/apps").json()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
