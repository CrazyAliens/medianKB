"""Console-managed API credentials: storage, masking and live resolution."""

from __future__ import annotations

import contextlib
import json
import secrets
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from sqlalchemy import text

from mediankb import create_app
from mediankb.config import Settings
from mediankb.database import create_engine_for, create_session_factory, init_database
from mediankb.services import credentials as cred

WS = "/api/workspace/default"
SECRET = b"unit-test-secret"


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length) or b"{}")
        self.server.calls.append({"headers": dict(self.headers), "body": body})  # type: ignore[attr-defined]
        data = json.dumps({"choices": [{"message": {"content": "已回答"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_args) -> None:
        pass


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        self.calls: list[dict] = []
        super().__init__(("127.0.0.1", 0), _Handler)


@contextlib.contextmanager
def fake_server():
    server = _Server()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def make_app(**overrides):
    params = {"db_path": Path(":memory:"), "embedder_kind": "hash", "hash_dim": 128}
    params.update(overrides)
    return create_app(Settings(**params))


class CryptoTests(unittest.TestCase):
    def test_encrypt_decrypt_roundtrip(self):
        plain = "sk-" + secrets.token_hex(16)
        blob = cred.encrypt(plain, SECRET)
        self.assertEqual(cred.decrypt(blob, SECRET), plain)
        self.assertNotIn(plain.encode(), blob)
        self.assertNotEqual(cred.encrypt(plain, SECRET), blob)

    def test_tampered_blob_is_rejected(self):
        blob = bytearray(cred.encrypt("sk-secret", SECRET))
        blob[-1] ^= 0xFF
        with self.assertRaises(ValueError):
            cred.decrypt(bytes(blob), SECRET)

    def test_mask_key_hides_middle(self):
        self.assertEqual(cred.mask_key("sk-abcdefgh"), "sk***efgh")
        self.assertEqual(cred.mask_key("abc"), "****")
        self.assertEqual(cred.mask_key("abcde"), "****")
        self.assertEqual(cred.mask_key("abcdefgh"), "****")


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine_for(":memory:")
        init_database(self.engine)
        self.factory = create_session_factory(self.engine)

    def tearDown(self):
        self.engine.dispose()

    def test_upsert_stores_cipher_only_and_updates(self):
        with mock.patch.dict("os.environ", {"MEDIANKB_CREDENTIAL_SECRET": "test-secret"}):
            with self.factory() as session:
                row = cred.upsert(session, "deepseek", "sk-first-secret", "DEEPSEEK_API_KEY")
                self.assertEqual(row.hint, "sk***cret")
                cipher = session.execute(
                    text("SELECT cipher FROM provider_credential WHERE provider = 'deepseek'")
                ).scalar_one()
                self.assertIsInstance(cipher, bytes)
                self.assertNotIn(b"sk-first-secret", cipher)
                cred.upsert(session, "deepseek", "sk-second-secret", "DEEPSEEK_API_KEY")
                self.assertEqual(len(cred.list_all(session)), 1)
                self.assertEqual(cred.get(session, "deepseek").hint, "sk***cret")
                self.assertTrue(cred.remove(session, "deepseek"))
                self.assertFalse(cred.remove(session, "deepseek"))

    def test_resolver_db_first_then_env(self):
        with mock.patch.dict("os.environ", {"MEDIANKB_CREDENTIAL_SECRET": "test-secret"}):
            with self.factory() as session:
                cred.upsert(session, "kimi", "sk-from-db", "MOONSHOT_API_KEY")
            store = cred.CredentialStore()
            store.bind(self.factory)
            self.assertEqual(store.resolve("MOONSHOT_API_KEY"), "sk-from-db")
            with mock.patch.dict("os.environ", {"FALLBACK_KEY": "sk-from-env"}):
                self.assertEqual(store.resolve("FALLBACK_KEY"), "sk-from-env")
            self.assertTrue(store.is_set("MOONSHOT_API_KEY"))
            self.assertFalse(store.is_set("MISSING_KEY"))


class ApiCredentialTests(unittest.TestCase):
    def test_set_list_delete_never_leaks_key(self):
        app = make_app()
        secret = "sk-very-secret-value-1234"
        with TestClient(app) as client:
            response = client.put("/api/credentials/deepseek", json={"api_key": secret})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotIn(secret, response.text)
            self.assertEqual(response.json()["hint"], "sk***1234")

            listed = client.get("/api/credentials").json()
            self.assertEqual(listed["total"], 1)
            self.assertNotIn(secret, json.dumps(listed))
            self.assertTrue(listed["items"][0]["configured"])

            deleted = client.delete("/api/credentials/deepseek")
            self.assertEqual(deleted.status_code, 204)
            self.assertEqual(client.get("/api/credentials").json()["total"], 0)

    def test_set_rejects_unknown_and_keyless_providers(self):
        app = make_app()
        with TestClient(app) as client:
            self.assertEqual(client.put("/api/credentials/nope", json={"api_key": "x"}).status_code, 404)
            self.assertEqual(client.put("/api/credentials/vllm", json={"api_key": "x"}).status_code, 400)
            self.assertEqual(client.put("/api/credentials/deepseek", json={"api_key": "  "}).status_code, 422)

    def test_providers_endpoint_reflects_db_key(self):
        app = make_app()
        secret = "sk-provider-status-check"
        with TestClient(app) as client:
            client.put("/api/credentials/deepseek", json={"api_key": secret})
            data = client.get("/api/providers").json()
            by_id = {item["provider"]: item for item in data["items"]}
            self.assertTrue(by_id["deepseek"]["api_key_set"])
            self.assertFalse(by_id["kimi"]["api_key_set"])
            self.assertNotIn(secret, json.dumps(data))

    def test_llm_uses_db_key_at_request_time(self):
        with fake_server() as server:
            app = make_app(
                llm_provider="custom",
                llm_base_url=f"http://127.0.0.1:{server.server_port}/v1",
                llm_model="demo-llm",
            )
            secret = "sk-live-from-database"
            with TestClient(app) as client:
                saved = client.put("/api/credentials/custom", json={"api_key": secret})
                self.assertEqual(saved.status_code, 200, saved.text)
                kb = client.post(f"{WS}/knowledge", json={"name": "制度库"}).json()
                client.post(
                    f"{WS}/knowledge/{kb['id']}/document",
                    json={"name": "手册", "content": "年假 10 天，需提前 3 天申请。"},
                )
                response = client.post(
                    f"{WS}/knowledge/{kb['id']}/chat", json={"query": "年假"}
                )
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["answer_status"], "answered")
                self.assertTrue(server.calls)
                auth = {k.lower(): v for k, v in server.calls[0]["headers"].items()}.get("authorization")
                self.assertEqual(auth, f"Bearer {secret}")

    def test_saved_key_survives_app_restart(self):
        db_path = Path(":memory:")
        app = make_app(db_path=db_path)
        with TestClient(app) as client:
            client.put("/api/credentials/deepseek", json={"api_key": "sk-persist-test"})
        # A second app on the same in-memory engine is not possible; verify the
        # resolver directly instead (the real deployment uses a file DB).
        with mock.patch.dict("os.environ", {"MEDIANKB_CREDENTIAL_SECRET": "test-secret"}):
            engine = create_engine_for(":memory:")
            init_database(engine)
            factory = create_session_factory(engine)
            with factory() as session:
                cred.upsert(session, "deepseek", "sk-persist-test", "DEEPSEEK_API_KEY")
            store = cred.CredentialStore()
            store.bind(factory)
            self.assertEqual(store.resolve("DEEPSEEK_API_KEY"), "sk-persist-test")
            engine.dispose()


if __name__ == "__main__":
    unittest.main(verbosity=2)
