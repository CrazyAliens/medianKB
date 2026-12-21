"""Per-knowledge settings: name/desc limits, upload limits, migration."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
import contextlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import inspect, select, text

from mediankb import create_app
from mediankb.config import Settings
from mediankb.database import create_engine_for, init_database
from mediankb.models import Embedding

WS = "/api/workspace/default"


def make_app(**overrides):
    params = {"db_path": Path(":memory:"), "embedder_kind": "hash", "hash_dim": 128}
    params.update(overrides)
    return create_app(Settings(**params))


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            body = {}
        self.server.calls.append({"path": self.path, "headers": dict(self.headers), "body": body})  # type: ignore[attr-defined]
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


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        self.calls: list[dict] = []
        super().__init__(("127.0.0.1", 0), _Handler)


@contextlib.contextmanager
def fake_embed_server():
    server = _Server()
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


class KbSettingsTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(make_app())
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def create(self, **body):
        return self.client.post(f"{WS}/knowledge", json={"name": "员工手册", **body})

    def test_defaults_and_update(self):
        r = self.create(desc="员工手册")
        self.assertEqual(r.status_code, 201, r.text)
        kb = r.json()
        self.assertEqual(kb["max_files_per_upload"], 50)
        self.assertIsNone(kb["max_file_size_mb"])
        updated = self.client.put(
            f"{WS}/knowledge/{kb['id']}",
            json={"name": "员工手册 2026", "desc": "更新后的描述", "max_files_per_upload": 5, "max_file_size_mb": 1.5},
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        data = updated.json()
        self.assertEqual(data["name"], "员工手册 2026")
        self.assertEqual(data["desc"], "更新后的描述")
        self.assertEqual(data["max_files_per_upload"], 5)
        self.assertEqual(data["max_file_size_mb"], 1.5)
        listed = self.client.get(f"{WS}/knowledge").json()["items"][0]
        self.assertEqual(listed["max_files_per_upload"], 5)
        self.assertEqual(listed["max_file_size_mb"], 1.5)

    def test_create_with_custom_limits(self):
        r = self.create(max_files_per_upload=10, max_file_size_mb=2.5)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["max_files_per_upload"], 10)
        self.assertEqual(r.json()["max_file_size_mb"], 2.5)

    def test_validation_boundaries(self):
        cases = [
            {"name": "长" * 65},
            {"name": "ok", "desc": "d" * 257},
            {"name": "ok", "max_files_per_upload": 0},
            {"name": "ok", "max_files_per_upload": 501},
            {"name": "ok", "max_file_size_mb": 0},
            {"name": "ok", "max_file_size_mb": 1025},
        ]
        for body in cases:
            with self.subTest(body=list(body.keys()), name=body.get("name", "")[:6]):
                r = self.client.post(f"{WS}/knowledge", json=body)
                self.assertEqual(r.status_code, 422, r.text)
        kb = self.create().json()
        r = self.client.put(f"{WS}/knowledge/{kb['id']}", json={"max_files_per_upload": 0})
        self.assertEqual(r.status_code, 422)
        r = self.client.put(f"{WS}/knowledge/{kb['id']}", json={"name": "x" * 65})
        self.assertEqual(r.status_code, 422)
        # 64 characters is allowed (MaxKB counter 64)
        r = self.client.put(f"{WS}/knowledge/{kb['id']}", json={"name": "名" * 64})
        self.assertEqual(r.status_code, 200, r.text)

    def test_meta_exposes_default_upload_size(self):
        meta = self.client.get("/api/meta").json()
        self.assertAlmostEqual(meta["max_upload_mb"], 20.0)

    def test_per_kb_size_limit_is_enforced(self):
        kb = self.create(name="限额库", max_file_size_mb=1.0).json()
        big = ("a" * 1100000).encode("utf-8")
        r = self.client.post(
            f"{WS}/knowledge/{kb['id']}/document/upload",
            files={"file": ("big.txt", big, "text/plain")},
        )
        self.assertEqual(r.status_code, 413, r.text[:200])
        self.assertEqual(r.json()["error"]["code"], "file_too_large")
        self.assertIn("1 MB", r.json()["error"]["message"])
        ok = self.client.post(
            f"{WS}/knowledge/{kb['id']}/document/upload",
            files={"file": ("small.txt", ("小文件内容" * 10).encode("utf-8"), "text/plain")},
        )
        self.assertEqual(ok.status_code, 201, ok.text)

    def test_kb_limit_overrides_global_setting(self):
        app = make_app(max_upload_mb=0.0005)  # ~512 bytes global default
        with TestClient(app) as client:
            kb_default = client.post(f"{WS}/knowledge", json={"name": "默认限额库"}).json()
            r = client.post(
                f"{WS}/knowledge/{kb_default['id']}/document/upload",
                files={"file": ("5000.txt", ("x" * 5000).encode("utf-8"), "text/plain")},
            )
            self.assertEqual(r.status_code, 413)
            kb_custom = client.post(
                f"{WS}/knowledge", json={"name": "自定义限额库", "max_file_size_mb": 1.0}
            ).json()
            ok = client.post(
                f"{WS}/knowledge/{kb_custom['id']}/document/upload",
                files={"file": ("5000.txt", ("x" * 5000).encode("utf-8"), "text/plain")},
            )
            self.assertEqual(ok.status_code, 201, ok.text)

    def test_old_knowledge_table_migration(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "old.db"
            con = sqlite3.connect(db_path)
            con.execute(
                "CREATE TABLE knowledge (id VARCHAR(36) PRIMARY KEY, name VARCHAR(150) NOT NULL, "
                "desc VARCHAR(256) NOT NULL, type VARCHAR(32) NOT NULL, scope VARCHAR(32) NOT NULL, "
                "embedding_model VARCHAR(200) NOT NULL, file_count_limit INTEGER NOT NULL, meta JSON NOT NULL, "
                "create_time DATETIME NOT NULL, update_time DATETIME NOT NULL)"
            )
            con.commit()
            con.close()
            engine = create_engine_for(db_path)
            init_database(engine)
            columns = {c["name"] for c in inspect(engine).get_columns("knowledge")}
            self.assertIn("max_files_per_upload", columns)
            self.assertIn("max_file_size_mb", columns)
            engine.dispose()


class ReembedTests(unittest.TestCase):
    def setUp(self):
        self.app = make_app()
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.kb = self.client.post(f"{WS}/knowledge", json={"name": "切换库"}).json()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def add_doc(self):
        r = self.client.post(
            f"{WS}/knowledge/{self.kb['id']}/document",
            json={"name": "手册", "content": "# 标题\n\n年假 10 天。\n\n## 病假\n\n病假需要医院证明。"},
        )
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def embedding_rows(self):
        with self.app.state.session_factory() as session:
            rows = session.execute(
                text("SELECT model, dim FROM embedding WHERE knowledge_id = :kid"),
                {"kid": self.kb["id"]},
            ).all()
        return rows

    def test_reembed_with_model_config_and_retrieval(self):
        self.add_doc()
        with fake_embed_server() as server:
            cfg = self.client.post(
                "/api/model-configs",
                json={
                    "category": "embedding",
                    "provider": "custom",
                    "model_name": "switch-embed",
                    "api_url": f"http://127.0.0.1:{server.server_port}/v1",
                    "api_key": "sk-switch-key-12345678",
                    "is_default": True,
                },
            )
            self.assertEqual(cfg.status_code, 201, cfg.text)
            cfg_id = cfg.json()["id"]
            r = self.client.post(f"{WS}/knowledge/{self.kb['id']}/reembed", json={"embedding_config_id": cfg_id})
            self.assertEqual(r.status_code, 200, r.text)
            data = r.json()
            self.assertEqual(data["embedded"], 2)
            self.assertEqual(data["dimension"], 3)
            expected_model = f"openai-compatible:switch-embed@http://127.0.0.1:{server.server_port}/v1"
            self.assertEqual(data["embedding_model"], expected_model)
            summary = data["knowledge"]
            self.assertEqual(summary["embedding_model"], expected_model)
            self.assertEqual(summary["meta"]["embedding_config_id"], cfg_id)
            rows = self.embedding_rows()
            self.assertEqual(len(rows), 2)
            self.assertTrue(all(model == expected_model and dim == 3 for model, dim in rows))
            # query-time retrieval goes through the same model (no mismatch)
            hits = self.client.post(
                f"{WS}/knowledge/{self.kb['id']}/hit_test",
                json={"query": "年假", "mode": "embedding", "top_k": 3},
            )
            self.assertEqual(hits.status_code, 200, hits.text)
            self.assertGreater(len(hits.json()["hits"]), 0)
            self.assertTrue(all(call["path"] == "/v1/embeddings" for call in server.calls))
            self.assertTrue(all(lower_headers(c).get("authorization") == "Bearer sk-switch-key-12345678" for c in server.calls))

    def test_reembed_service_default_and_meta_cleanup(self):
        self.add_doc()
        # fall back to the service-wide embedder (hash in this test app)
        r = self.client.post(f"{WS}/knowledge/{self.kb['id']}/reembed", json={})
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertEqual(data["embedded"], 2)
        self.assertEqual(data["embedding_model"], "median-hash-128@v1")
        self.assertEqual(data["dimension"], 128)
        summary = data["knowledge"]
        self.assertEqual(summary["embedding_model"], "median-hash-128@v1")
        self.assertNotIn("embedding_config_id", summary["meta"])
        rows = self.embedding_rows()
        self.assertTrue(all(model == "median-hash-128@v1" and dim == 128 for model, dim in rows))

    def test_reembed_empty_kb_only_records_model(self):
        r = self.client.post(f"{WS}/knowledge/{self.kb['id']}/reembed", json={})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["embedded"], 0)
        self.assertEqual(r.json()["dimension"], 0)
        self.assertEqual(r.json()["knowledge"]["embedding_model"], "median-hash-128@v1")
        self.assertEqual(self.embedding_rows(), [])

    def test_reembed_rejections(self):
        self.assertEqual(
            self.client.post(f"{WS}/knowledge/{self.kb['id']}/reembed", json={"embedding_config_id": "nope"}).status_code,
            404,
        )
        llm_cfg = self.client.post(
            "/api/model-configs",
            json={
                "category": "llm",
                "provider": "custom",
                "model_name": "not-embedding",
                "api_url": "http://127.0.0.1:9/v1",
            },
        ).json()
        r = self.client.post(f"{WS}/knowledge/{self.kb['id']}/reembed", json={"embedding_config_id": llm_cfg["id"]})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["error"]["code"], "model_config_category_mismatch")
        disabled = self.client.post(
            "/api/model-configs",
            json={
                "category": "embedding",
                "provider": "hash",
                "model_name": "median-hash",
                "enabled": False,
                "is_default": False,
            },
        ).json()
        r = self.client.post(f"{WS}/knowledge/{self.kb['id']}/reembed", json={"embedding_config_id": disabled["id"]})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["error"]["code"], "model_config_disabled")


if __name__ == "__main__":
    unittest.main(verbosity=2)
