"""Security hardening regression tests (v0.19): headers, lockout, passwords, audit, SSRF."""

from __future__ import annotations

import os
import socket
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from mediankb import create_app
from mediankb.config import Settings
from mediankb.core.url_safety import UnsafeUrlError, check_outbound_url
from mediankb.core import url_safety
from mediankb.services import auth as auth_service


def make_app(**overrides):
    return create_app(
        Settings(
            db_path=Path(":memory:"),
            embedder_kind="hash",
            hash_dim=128,
            auth_enabled=True,
            admin_password="first-pass",
            **overrides,
        )
    )


class SecurityHeadersTests(unittest.TestCase):
    def test_baseline_headers_and_csp(self):
        app = create_app(Settings(db_path=Path(":memory:"), embedder_kind="hash", hash_dim=128))
        with TestClient(app) as client:
            r = client.get("/api/health")
            h = r.headers
            self.assertEqual(h.get("x-content-type-options"), "nosniff")
            self.assertEqual(h.get("x-frame-options"), "DENY")
            self.assertEqual(h.get("referrer-policy"), "no-referrer")
            self.assertIn("camera=()", h.get("permissions-policy", ""))
            csp = h.get("content-security-policy", "")
            self.assertIn("default-src 'self'", csp)
            self.assertIn("script-src 'self'", csp)
            self.assertNotIn("unsafe-inline", csp.split("script-src")[1].split(";")[0])
            self.assertIn("frame-ancestors 'none'", csp)
            self.assertIn("object-src 'none'", csp)
            self.assertIsNone(h.get("strict-transport-security"))

            https = client.get("/api/health", headers={"X-Forwarded-Proto": "https"})
            self.assertIn("max-age=31536000", https.headers.get("strict-transport-security", ""))

            docs = client.get("/docs")
            self.assertEqual(docs.status_code, 200)
            self.assertIn("cdn.jsdelivr.net", docs.headers.get("content-security-policy", ""))

    def test_auth_error_responses_also_carry_headers(self):
        app = make_app()
        with TestClient(app) as client:
            r = client.get("/api/apps")
            self.assertEqual(r.status_code, 401)
            self.assertEqual(r.headers.get("x-content-type-options"), "nosniff")
            self.assertIn("default-src 'self'", r.headers.get("content-security-policy", ""))

            login = client.post("/api/auth/login", json={"username": "admin", "password": "first-pass"})
            self.assertEqual(login.status_code, 200)
            self.assertEqual(login.headers.get("cache-control"), "no-store")


class SecurityAuthTests(unittest.TestCase):
    def setUp(self):
        auth_service.reset_login_throttle()
        self.app = make_app()
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.addCleanup(auth_service.reset_login_throttle)

    def login(self, username="admin", password="first-pass"):
        r = self.client.post("/api/auth/login", json={"username": username, "password": password})
        return r

    def token(self):
        return self.login().json()["token"]

    def auth(self, token):
        return {"Authorization": f"Bearer {token}"}

    # ------------------------------------------------------------ passwords
    def test_weak_passwords_are_rejected(self):
        token = self.token()
        ah = self.auth(token)
        # too short → schema validation; weak classes / common passwords → policy error
        for bad in ("abcdefgh", "12345678", "admin123", "aaaaaaaa", "password"):
            r = self.client.post("/api/users", json={"username": "weakuser", "password": bad}, headers=ah)
            self.assertEqual(r.status_code, 422, (bad, r.text))
            self.assertEqual(r.json()["error"]["code"], "weak_password", bad)
        self.assertEqual(
            self.client.post("/api/users", json={"username": "shorty", "password": "abc1"}, headers=ah).status_code,
            422,
        )

        created = self.client.post("/api/users", json={"username": "gooduser", "password": "GoodPass1"}, headers=ah)
        self.assertEqual(created.status_code, 201, created.text)
        uid = created.json()["id"]
        reset = self.client.patch(f"/api/users/{uid}", json={"password": "abcdefgh"}, headers=ah)
        self.assertEqual(reset.status_code, 422)
        self.assertEqual(reset.json()["error"]["code"], "weak_password")

        good = self.login("gooduser", "GoodPass1")
        self.assertEqual(good.status_code, 200)
        change = self.client.post(
            "/api/auth/change-password",
            json={"old_password": "GoodPass1", "new_password": "12345678"},
            headers=self.auth(good.json()["token"]),
        )
        self.assertEqual(change.status_code, 422)
        self.assertEqual(change.json()["error"]["code"], "weak_password")
        ok = self.client.post(
            "/api/auth/change-password",
            json={"old_password": "GoodPass1", "new_password": "NewPass!2"},
            headers=self.auth(good.json()["token"]),
        )
        self.assertEqual(ok.status_code, 200, ok.text)

    # --------------------------------------------------------------- lockout
    def test_login_lockout_after_repeated_failures(self):
        for i in range(4):
            r = self.login("admin", "wrong-password")
            self.assertEqual(r.status_code, 401, (i, r.text))
        fifth = self.login("admin", "wrong-password")
        self.assertEqual(fifth.status_code, 429)
        self.assertEqual(fifth.json()["error"]["code"], "too_many_attempts")

        # Even the correct password is refused while the key is locked.
        locked = self.login("admin", "first-pass")
        self.assertEqual(locked.status_code, 429)
        self.assertEqual(locked.json()["error"]["code"], "too_many_attempts")

        # A different username is not affected by this key's lockout.
        self.assertEqual(self.client.post("/api/auth/login", json={"username": "nobody", "password": "x"}).status_code, 401)

        auth_service.reset_login_throttle()
        self.assertEqual(self.login("admin", "first-pass").status_code, 200)

    # ------------------------------------------------------------------ audit
    def test_audit_log_records_and_requires_users_permission(self):
        adm = self.login()
        ah = self.auth(adm.json()["token"])
        self.login("admin", "wrong-password")  # login_failed

        role = self.client.post("/api/roles", json={"name": "审计观察员", "permissions": ["agents"]}, headers=ah)
        self.assertEqual(role.status_code, 201, role.text)
        created = self.client.post("/api/users", json={"username": "auditee", "password": "GoodPass1"}, headers=ah)
        self.assertEqual(created.status_code, 201, created.text)
        uid = created.json()["id"]
        self.assertEqual(self.client.patch(f"/api/users/{uid}", json={"name": "改个名"}, headers=ah).status_code, 200)
        self.assertEqual(self.client.delete(f"/api/users/{uid}", headers=ah).status_code, 204)
        self.assertEqual(self.client.post("/api/auth/logout", headers=ah).status_code, 200)

        # A fresh admin login is needed to read the log (the previous one logged out).
        ah = self.auth(self.token())
        logs = self.client.get("/api/audit-logs?limit=200", headers=ah)
        self.assertEqual(logs.status_code, 200, logs.text)
        actions = [item["action"] for item in logs.json()["items"]]
        for expected in ("login", "login_failed", "role_create", "user_create", "user_update", "user_delete", "logout"):
            self.assertIn(expected, actions)
        failed = next(i for i in logs.json()["items"] if i["action"] == "login_failed")
        self.assertEqual(failed["username"], "admin")
        self.assertTrue(failed["ip"])
        only_users = self.client.get("/api/audit-logs?action=user_create", headers=ah).json()["items"]
        self.assertEqual([i["action"] for i in only_users], ["user_create"])

        # Non-admins without `users` permission cannot read the audit log.
        observer = self.client.post(
            "/api/users", json={"username": "observer", "password": "GoodPass1", "role_id": role.json()["id"]}, headers=ah
        )
        self.assertEqual(observer.status_code, 201, observer.text)
        obs = self.login("observer", "GoodPass1")
        self.assertEqual(obs.status_code, 200)
        denied = self.client.get("/api/audit-logs", headers=self.auth(obs.json()["token"]))
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json()["error"]["code"], "permission_denied")

    # ------------------------------------------------------------------- ssrf
    def test_tool_and_model_urls_blocked_for_ssrf(self):
        token = self.token()
        ah = self.auth(token)
        base = {
            "name": "内网探测", "description": "", "tool_type": "tool",
            "config": {"openapi_url": "https://example.com/openapi.json", "endpoint": "https://api.example.com/v1", "auth_type": "bearer"},
            "secret": "sk-tool-secret-12345678",
        }
        for bad in ("http://169.254.169.254/latest/meta-data", "http://10.0.0.5/v1", "http://192.168.1.20/v1"):
            payload = dict(base, config=dict(base["config"], endpoint=bad))
            r = self.client.post("/api/tools", json=payload, headers=ah)
            self.assertEqual(r.status_code, 422, (bad, r.text))
            self.assertEqual(r.json()["error"]["code"], "unsafe_tool_url", bad)

        local = self.client.post(
            "/api/tools", json=dict(base, config=dict(base["config"], endpoint="http://127.0.0.1:11434/v1")), headers=ah
        )
        self.assertEqual(local.status_code, 201, local.text)

        # model config validation uses the same guard
        from mediankb.services import model_configs as mc

        with self.assertRaises(Exception) as ctx:
            mc._validate_url("http://10.0.0.5:8000/v1")
        self.assertEqual(getattr(ctx.exception, "code", ""), "unsafe_api_url")
        mc._validate_url("http://127.0.0.1:11434/v1")  # local model: allowed


class UrlSafetyTests(unittest.TestCase):
    def tearDown(self):
        url_safety._resolve_host.cache_clear()

    def test_blocks_private_link_local_and_metadata(self):
        for bad in (
            "http://169.254.169.254/latest/meta-data",
            "http://10.0.0.1/",
            "http://192.168.1.10/x",
            "http://172.16.5.4/",
            "http://0.0.0.0/",
            "http://[fe80::1]/",
            "http://[fd00::1]/",
            "http://100.64.0.1/",
            "ftp://example.com/x",
            "not-a-url",
        ):
            with self.subTest(url=bad):
                with self.assertRaises(UnsafeUrlError):
                    check_outbound_url(bad)

    def test_loopback_and_public_allowed(self):
        for ok in ("http://127.0.0.1:11434/v1", "http://[::1]:11434/v1", "http://localhost:8000", "https://example.com/x"):
            with self.subTest(url=ok):
                check_outbound_url(ok)

    def test_dns_resolution_to_private_is_blocked(self):
        url_safety._resolve_host.cache_clear()
        fake = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.9.9.9", 0))]
        with mock.patch("mediankb.core.url_safety.socket.getaddrinfo", return_value=fake):
            with self.assertRaises(UnsafeUrlError):
                check_outbound_url("http://intranet.example/x")

    def test_env_allowlist_and_private_override(self):
        with mock.patch.dict(os.environ, {"MEDIANKB_SSRF_ALLOW_HOSTS": "10.1.2.3"}, clear=False):
            check_outbound_url("http://10.1.2.3/x")
            with self.assertRaises(UnsafeUrlError):
                check_outbound_url("http://10.1.2.4/x")
        with mock.patch.dict(os.environ, {"MEDIANKB_SSRF_ALLOW_PRIVATE": "1"}, clear=False):
            check_outbound_url("http://10.1.2.4/x")


if __name__ == "__main__":
    unittest.main(verbosity=2)
