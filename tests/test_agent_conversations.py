"""Agent conversation tests for the standalone chat window."""

from __future__ import annotations

import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from mediankb import create_app
from mediankb.config import Settings


class FakeLLM:
    def __init__(self, answer="这是测试回答"):
        self.model = "fake-llm"
        self.answer = answer
        self.calls = []

    def chat(self, messages):
        self.calls.append(messages)
        return self.answer


def make_app():
    return create_app(Settings(db_path=Path(":memory:"), embedder_kind="hash", hash_dim=128))


class AgentConversationTests(unittest.TestCase):
    def setUp(self):
        self.app = make_app()
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def create(self, **extra):
        payload = {"name": "会话助手", "app_type": "simple"}
        payload.update(extra)
        r = self.client.post("/api/apps", json=payload)
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def test_conversation_lifecycle_and_messages(self):
        self.app.state.llm = FakeLLM("回复内容")
        app = self.create(settings={"history_count": 3})
        app_id = app["id"]

        empty = self.client.get(f"/api/apps/{app_id}/conversations").json()
        self.assertEqual(empty, {"items": [], "total": 0})

        created = self.client.post(f"/api/apps/{app_id}/conversations")
        self.assertEqual(created.status_code, 201, created.text)
        conv = created.json()
        self.assertEqual(conv["app_id"], app_id)
        self.assertEqual(conv["title"], "")
        self.assertEqual(conv["message_count"], 0)
        conv_id = conv["id"]

        first = self.client.post(f"/api/apps/{app_id}/chat", json={"query": "我是谁", "conversation_id": conv_id})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["answer"], "回复内容")

        listed = self.client.get(f"/api/apps/{app_id}/conversations").json()
        self.assertEqual(listed["total"], 1)
        row = listed["items"][0]
        self.assertEqual(row["id"], conv_id)
        self.assertEqual(row["title"], "我是谁")
        self.assertEqual(row["message_count"], 1)

        second = self.client.post(f"/api/apps/{app_id}/chat", json={"query": "继续", "conversation_id": conv_id})
        self.assertEqual(second.status_code, 200, second.text)
        # History is limited to the current conversation.
        self.assertEqual(len(self.app.state.llm.calls[1]), 3)
        self.assertEqual(self.app.state.llm.calls[1][0], {"role": "user", "content": "我是谁"})
        self.assertEqual(self.app.state.llm.calls[1][1], {"role": "assistant", "content": "回复内容"})
        self.assertEqual(self.app.state.llm.calls[1][2], {"role": "user", "content": "继续"})

        detail = self.client.get(f"/api/apps/{app_id}/conversations/{conv_id}").json()
        self.assertEqual(detail["message_count"], 2)
        self.assertEqual([m["question"] for m in detail["messages"]], ["我是谁", "继续"])
        self.assertEqual(detail["messages"][0]["answer"], "回复内容")

        # Another conversation stays separate.
        other = self.client.post(f"/api/apps/{app_id}/conversations").json()
        self.client.post(f"/api/apps/{app_id}/chat", json={"query": "新对话问题", "conversation_id": other["id"]})
        listed = self.client.get(f"/api/apps/{app_id}/conversations").json()
        self.assertEqual(listed["total"], 2)
        titles = {i["title"] for i in listed["items"]}
        self.assertEqual(titles, {"我是谁", "新对话问题"})

        # Delete removes the conversation and its messages.
        self.assertEqual(self.client.delete(f"/api/apps/{app_id}/conversations/{conv_id}").status_code, 204)
        self.assertEqual(self.client.get(f"/api/apps/{app_id}/conversations/{conv_id}").status_code, 404)
        after = self.client.get(f"/api/apps/{app_id}/conversations").json()
        self.assertEqual(after["total"], 1)
        self.assertEqual(after["items"][0]["id"], other["id"])
        self.assertEqual(self.client.get(f"/api/apps/{app_id}/chat/records").json()["total"], 1)

    def test_validation_and_scope(self):
        app = self.create()
        other_app = self.create(name="另一个")
        app_id, other_id = app["id"], other_app["id"]
        conv_id = self.client.post(f"/api/apps/{app_id}/conversations").json()["id"]

        bad = self.client.post(f"/api/apps/{app_id}/chat", json={"query": "hi", "conversation_id": "nope"})
        self.assertEqual(bad.status_code, 404)
        self.assertEqual(bad.json()["error"]["code"], "conversation_not_found")

        # A conversation cannot be read or deleted through another agent.
        self.assertEqual(self.client.get(f"/api/apps/{other_id}/conversations/{conv_id}").status_code, 404)
        self.assertEqual(self.client.delete(f"/api/apps/{other_id}/conversations/{conv_id}").status_code, 404)
        self.assertEqual(self.client.get("/api/apps/nope/conversations").status_code, 404)

    def test_advanced_agent_conversation_uses_workflow(self):
        app = self.create(app_type="agent")
        app_id = app["id"]
        wf = {
            "nodes": [
                {"id": "start", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
                {"id": "reply-1", "type": "reply", "position": {"x": 300, "y": 0}, "data": {"content": "回复：{start:question}"}},
            ],
            "edges": [{"id": "e1", "source": "start", "target": "reply-1"}],
            "viewport": None,
            "default_models": {},
        }
        self.assertEqual(self.client.put(f"/api/apps/{app_id}/workflow", json=wf).status_code, 200)
        conv_id = self.client.post(f"/api/apps/{app_id}/conversations").json()["id"]
        r = self.client.post(f"/api/apps/{app_id}/chat", json={"query": "你好", "conversation_id": conv_id})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["answer"], "回复：你好")
        detail = self.client.get(f"/api/apps/{app_id}/conversations/{conv_id}").json()
        self.assertEqual(detail["title"], "你好")
        self.assertEqual(detail["messages"][0]["answer"], "回复：你好")


if __name__ == "__main__":
    unittest.main(verbosity=2)
