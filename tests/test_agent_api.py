"""External agent API tests: API keys, publish gating and the workflow runtime."""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from mediankb import create_app
from mediankb.config import Settings

WS = "/api/workspace/default"


class FakeLLM:
    def __init__(self, answer="这是测试回答"):
        self.model = "fake-llm"
        self.answer = answer
        self.calls = []

    def chat(self, messages):
        self.calls.append(messages)
        return self.answer


def make_app(**overrides):
    return create_app(Settings(db_path=Path(":memory:"), embedder_kind="hash", hash_dim=128, **overrides))


class AgentApiAccessTests(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {"MEDIANKB_CREDENTIAL_SECRET": "test-secret"})
        env.start()
        self.addCleanup(env.stop)
        self.app = make_app()
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def create(self, **extra):
        payload = {"name": "API 助手", "app_type": "simple"}
        payload.update(extra)
        r = self.client.post("/api/apps", json=payload)
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def make_key(self, app_id):
        r = self.client.post(f"/api/apps/{app_id}/api-key")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["api_key"]

    def publish(self, app_id):
        r = self.client.patch(f"/api/apps/{app_id}", json={"published": True})
        self.assertEqual(r.status_code, 200, r.text)

    def call_open(self, app_id, key, query="你好"):
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        return self.client.post(f"/api/open/agents/{app_id}/chat", json={"query": query}, headers=headers)

    # ------------------------------------------------------------- key lifecycle
    def test_key_lifecycle_and_access_info(self):
        app = self.create()
        info = self.client.get(f"/api/apps/{app['id']}/api-access").json()
        self.assertFalse(info["has_key"])
        self.assertIsNone(info["api_key"])
        self.assertFalse(info["published"])
        self.assertEqual(info["endpoint_url"], f"/api/open/agents/{app['id']}/chat")

        key1 = self.make_key(app["id"])
        self.assertTrue(key1.startswith("mkb_"))
        info = self.client.get(f"/api/apps/{app['id']}/api-access").json()
        self.assertTrue(info["has_key"])
        self.assertEqual(info["api_key"], key1)
        self.assertIn("…", info["api_key_hint"])

        key2 = self.make_key(app["id"])
        self.assertNotEqual(key1, key2)
        self.assertEqual(self.client.get(f"/api/apps/{app['id']}/api-access").json()["api_key"], key2)

        revoked = self.client.delete(f"/api/apps/{app['id']}/api-key")
        self.assertEqual(revoked.status_code, 200, revoked.text)
        self.assertFalse(revoked.json()["has_key"])
        self.assertIsNone(self.client.get(f"/api/apps/{app['id']}/api-access").json()["api_key"])

    def test_unknown_app_and_missing_key(self):
        self.assertEqual(self.client.get("/api/apps/nope/api-access").status_code, 404)
        app = self.create()
        r = self.call_open(app["id"], "mkb_whatever")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["error"]["code"], "agent_api_key_missing")

    # ------------------------------------------------------------- access gating
    def test_external_chat_requires_valid_key_published_and_enabled(self):
        app = self.create()
        app_id = app["id"]
        key = self.make_key(app_id)

        missing = self.call_open(app_id, "")
        self.assertEqual(missing.status_code, 401)
        self.assertEqual(missing.json()["error"]["code"], "agent_api_key_required")

        invalid = self.call_open(app_id, "mkb_wrong")
        self.assertEqual(invalid.status_code, 401)
        self.assertEqual(invalid.json()["error"]["code"], "invalid_agent_api_key")

        not_published = self.call_open(app_id, key)
        self.assertEqual(not_published.status_code, 403)
        self.assertEqual(not_published.json()["error"]["code"], "agent_not_published")

        self.publish(app_id)
        ok = self.call_open(app_id, key)
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertIn(ok.json()["answer_status"], {"no_llm", "answered"})

        # X-API-Key is accepted as an alternative to Authorization: Bearer.
        alt = self.client.post(
            f"/api/open/agents/{app_id}/chat", json={"query": "你好"}, headers={"X-API-Key": key}
        )
        self.assertEqual(alt.status_code, 200, alt.text)

        self.client.patch(f"/api/apps/{app_id}", json={"enabled": False})
        disabled = self.call_open(app_id, key)
        self.assertEqual(disabled.status_code, 403)
        self.assertEqual(disabled.json()["error"]["code"], "agent_disabled")

        # Rotating the key invalidates the previous one immediately.
        self.client.patch(f"/api/apps/{app_id}", json={"enabled": True})
        new_key = self.make_key(app_id)
        self.assertEqual(self.call_open(app_id, key).status_code, 401)
        self.assertEqual(self.call_open(app_id, new_key).status_code, 200)

    # ---------------------------------------------------------- simple agent call
    def test_simple_agent_external_chat_uses_llm_and_logs_record(self):
        self.app.state.llm = FakeLLM("外部调用回答")
        app = self.create(settings={"system_prompt": "你是助手", "user_prompt": "请回答：{question}"})
        self.publish(app["id"])
        key = self.make_key(app["id"])
        r = self.call_open(app["id"], key, query="你好")
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertEqual(data["answer"], "外部调用回答")
        self.assertEqual(data["answer_status"], "answered")
        self.assertEqual(data["llm_model"], "fake-llm")
        logs = self.client.get(f"/api/apps/{app['id']}/chat/records").json()
        self.assertEqual(logs["total"], 1)
        self.assertEqual(logs["items"][0]["question"], "你好")

    def test_unsupported_app_type_is_rejected(self):
        app = self.create(app_type="workflow")
        self.publish(app["id"])
        key = self.make_key(app["id"])
        r = self.call_open(app["id"], key)
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["error"]["code"], "agent_type_not_supported")

    # ------------------------------------------------------- advanced-agent runtime
    def _advanced(self):
        app = self.create(app_type="agent")
        self.publish(app["id"])
        key = self.make_key(app["id"])
        return app["id"], key

    @staticmethod
    def _node(node_id, node_type, x=0, y=0, data=None):
        return {"id": node_id, "type": node_type, "position": {"x": x, "y": y}, "data": data or {}}

    def put_workflow(self, app_id, nodes, edges):
        r = self.client.put(
            f"/api/apps/{app_id}/workflow", json={"nodes": nodes, "edges": edges, "viewport": None}
        )
        self.assertEqual(r.status_code, 200, r.text)

    def test_advanced_static_reply_and_variable_interpolation(self):
        app_id, key = self._advanced()
        self.put_workflow(
            app_id,
            [
                self._node("start", "start"),
                self._node("reply-1", "reply", data={"content": "收到：{start:question}"}),
            ],
            [{"id": "e1", "source": "start", "target": "reply-1"}],
        )
        r = self.call_open(app_id, key, query="你是谁")
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertEqual(data["answer"], "收到：你是谁")
        self.assertEqual(data["answer_status"], "answered")
        self.assertIsNone(data["llm_model"])
        self.assertEqual(data["citations"], [])

    def test_advanced_missing_workflow_reports_clear_error(self):
        app_id, key = self._advanced()
        r = self.call_open(app_id, key)
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["error"]["code"], "agent_workflow_missing")

    def test_debug_chat_uses_workflow_for_advanced_agent(self):
        app_id, _key = self._advanced()
        self.put_workflow(
            app_id,
            [self._node("start", "start"), self._node("reply-1", "reply", data={"content": "调试：{start:question}"})],
            [{"id": "e1", "source": "start", "target": "reply-1"}],
        )
        r = self.client.post(f"/api/apps/{app_id}/chat", json={"query": "预览问题"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["answer"], "调试：预览问题")
        logs = self.client.get(f"/api/apps/{app_id}/chat/records").json()
        self.assertEqual(logs["total"], 1)

    def test_advanced_unsupported_node_returns_422(self):
        app_id, key = self._advanced()
        self.put_workflow(
            app_id,
            [self._node("start", "start"), self._node("tts-1", "tts")],
            [{"id": "e1", "source": "start", "target": "tts-1"}],
        )
        r = self.call_open(app_id, key)
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["error"]["code"], "agent_node_unsupported")

    def test_advanced_kb_condition_llm_flow(self):
        # A knowledge base with one grounded fact.
        kb = self.client.post(f"{WS}/knowledge", json={"name": "制度库"}).json()
        self.client.post(
            f"{WS}/knowledge/{kb['id']}/document",
            json={"name": "员工手册", "content": "# 年假\n\n年假 10 天，需提前 3 天申请。"},
        )
        fake = FakeLLM("年假 10 天 [1]")
        self.app.state.llm = fake
        app_id, key = self._advanced()
        nodes = [
            self._node("start", "start"),
            self._node("kb-search-1", "kb_search", data={"knowledge_ids": [kb["id"]], "mode": "keywords", "top_k": 5}),
            self._node(
                "condition-1", "condition",
                data={"branches": [
                    {"id": "b1", "label": "命中知识库", "field": "kb-search-1:hits", "operator": "not_empty", "value": ""},
                    {"id": "b2", "label": "未命中", "field": "kb-search-1:hits", "operator": "is_empty", "value": ""},
                ]},
            ),
            self._node("reply-1", "reply", data={"content": "未找到相关资料"}),
            self._node("llm-1", "llm", data={
                "model": "", "system_prompt": "", "user_prompt": "已知信息：{data}\n用户问题：{question}", "history_count": 0,
            }),
            self._node("reply-2", "reply", data={"content": "{llm-1:answer}"}),
        ]
        # Branch i maps to the i-th outgoing edge of the condition node.
        edges = [
            {"id": "e1", "source": "start", "target": "kb-search-1"},
            {"id": "e2", "source": "kb-search-1", "target": "condition-1"},
            {"id": "e3", "source": "condition-1", "target": "llm-1"},
            {"id": "e4", "source": "condition-1", "target": "reply-1"},
            {"id": "e5", "source": "llm-1", "target": "reply-2"},
        ]
        self.put_workflow(app_id, nodes, edges)

        hit = self.call_open(app_id, key, query="年假几天").json()
        self.assertEqual(hit["answer"], "年假 10 天 [1]")
        self.assertEqual(hit["answer_status"], "answered")
        self.assertEqual(hit["llm_model"], "fake-llm")
        self.assertTrue(hit["citations"])
        self.assertIn("年假", fake.calls[0][-1]["content"])

        # No keyword hit → condition falls through to the static miss reply, LLM not called again.
        miss = self.call_open(app_id, key, query="量子计算机构造").json()
        self.assertEqual(miss["answer"], "未找到相关资料")
        self.assertEqual(miss["citations"], [])
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(self.client.get(f"/api/apps/{app_id}/chat/records").json()["total"], 2)

    # ------------------------------------------------------------- admin token
    def test_open_api_uses_agent_key_not_global_admin_token(self):
        app = make_app(admin_token="admin-secret")
        with TestClient(app) as client:
            r = client.post("/api/apps", json={"name": "令牌助手", "app_type": "simple"}, headers={"X-Admin-Token": "admin-secret"})
            self.assertEqual(r.status_code, 201, r.text)
            app_id = r.json()["id"]
            key_r = client.post(f"/api/apps/{app_id}/api-key", headers={"X-Admin-Token": "admin-secret"})
            self.assertEqual(key_r.status_code, 200, key_r.text)
            key = key_r.json()["api_key"]
            client.patch(f"/api/apps/{app_id}", json={"published": True}, headers={"X-Admin-Token": "admin-secret"})
            # The open endpoint must not need the global admin token.
            open_r = client.post(f"/api/open/agents/{app_id}/chat", json={"query": "hi"}, headers={"Authorization": f"Bearer {key}"})
            self.assertEqual(open_r.status_code, 200, open_r.text)
            # Other console endpoints still require it.
            self.assertEqual(client.get("/api/apps").status_code, 401)


if __name__ == "__main__":
    unittest.main(verbosity=2)
