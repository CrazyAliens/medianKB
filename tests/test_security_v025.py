"""v0.25 (F-03..F-12) regression tests: proxy-aware throttle, SSRF connect check,
fail-closed routes, same-password, forced password change, audit 403/retention, docs gating, JWT aud.
"""

from __future__ import annotations

import os
import socket
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

import jwt as pyjwt
from fastapi.testclient import TestClient
from starlette.requests import Request

from mediankb import create_app
from mediankb.config import Settings
from mediankb.core import url_safety
from mediankb.models import AuditLog, utcnow
from mediankb.services import audit as audit_service
from mediankb.services import auth as auth_service


def make_app(**kw):
    opts = dict(db_path=Path(":memory:"), embedder_kind="hash", hash_dim=128, auth_enabled=True, admin_password="first-pass")
    opts.update(kw)
    return create_app(Settings(**opts))


class PortedFindingsTests(unittest.TestCase):
    def setUp(self):
        auth_service.reset_login_throttle()
        self.addCleanup(auth_service.reset_login_throttle)

    def login(self, c, username="admin", password="first-pass"):
        return c.post("/api/auth/login", json={"username": username, "password": password})

    # ------------------------------------------------------------------ F-04
    def test_f04_forwarded_for_only_from_trusted_proxy(self):
        scope = {
            "type": "http", "method": "GET", "path": "/api/auth/login", "raw_path": b"/api/auth/login",
            "query_string": b"", "scheme": "http", "http_version": "1.1",
            "server": ("127.0.0.1", 8780), "client": ("127.0.0.1", 40000),
            "headers": [(b"x-forwarded-for", b"203.0.113.7, 10.0.0.1")],
        }
        req = Request(scope)
        self.assertEqual(audit_service.client_ip(req, Settings(trusted_proxies=("127.0.0.1",))), "203.0.113.7")
        self.assertEqual(audit_service.client_ip(req, Settings(trusted_proxies=())), "127.0.0.1")
        # header spoofing does not bypass the lock when the peer is not a trusted proxy
        self.assertEqual(audit_service.client_ip(req, Settings(trusted_proxies=("10.9.9.9",))), "127.0.0.1")

    def test_f04_untrusted_xff_spoof_still_locks(self):
        app = make_app()
        with TestClient(app) as c:
            codes = []
            for i in range(5):
                r = c.post(
                    "/api/auth/login",
                    json={"username": "admin", "password": "wrong-pass-1"},
                    headers={"X-Forwarded-For": f"198.51.100.{i}"},
                )
                codes.append(r.status_code)
            self.assertEqual(codes, [401, 401, 401, 401, 429])

    def test_f04_trusted_proxy_xff_is_used(self):
        app = make_app(trusted_proxies=("testclient",))
        with TestClient(app) as c:
            codes = []
            for i in range(5):
                r = c.post(
                    "/api/auth/login",
                    json={"username": "admin", "password": "wrong-pass-1"},
                    headers={"X-Forwarded-For": f"198.51.100.{i}"},
                )
                codes.append(r.status_code)
            # each forwarded client IP has its own bucket → no lock-out from one address
            self.assertEqual(codes, [401, 401, 401, 401, 401])

    # ------------------------------------------------------------------ F-05
    def test_f05_connect_time_validation_blocks_private_resolution(self):
        infos = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 80))]
        with mock.patch.object(socket, "getaddrinfo", return_value=infos):
            with self.assertRaises(url_safety.UnsafeUrlError):
                url_safety._connect_checked("evil.example", 80, 1.0)

    def test_f05_loopback_can_be_disabled(self):
        old = os.environ.get("MEDIANKB_SSRF_ALLOW_LOOPBACK")
        os.environ["MEDIANKB_SSRF_ALLOW_LOOPBACK"] = "0"
        try:
            with self.assertRaises(url_safety.UnsafeUrlError):
                url_safety.check_outbound_url("http://127.0.0.1:11434/v1")
            with self.assertRaises(url_safety.UnsafeUrlError):
                url_safety.check_outbound_url("http://localhost:11434/v1")
        finally:
            if old is None:
                os.environ.pop("MEDIANKB_SSRF_ALLOW_LOOPBACK", None)
            else:
                os.environ["MEDIANKB_SSRF_ALLOW_LOOPBACK"] = old
        # default stays allowed (local LLM servers)
        url_safety.check_outbound_url("http://127.0.0.1:11434/v1")

    # ------------------------------------------------------------------ F-06
    def test_f06_unknown_routes_fail_closed_and_all_registered(self):
        app = make_app()
        self.assertEqual(auth_service.permission_for_path("GET", "/api/some-future-endpoint"), auth_service.UNMAPPED_PERMISSION)
        from starlette.routing import Route
        import re
        for r in app.routes:
            if isinstance(r, Route) and r.path.startswith("/api"):
                path = re.sub(r"\{[^}]+\}", "x", r.path)
                for method in sorted((r.methods or []) - {"HEAD", "OPTIONS"}):
                    needed = auth_service.permission_for_path(method, path)
                    self.assertNotEqual(needed, auth_service.UNMAPPED_PERMISSION, (method, r.path))

    # ------------------------------------------------------------------ F-08
    def test_f08_password_cannot_be_reused_as_new(self):
        app = make_app()
        with TestClient(app) as c:
            t = self.login(c).json()["token"]
            h = {"Authorization": "Bearer " + t}
            r = c.post("/api/auth/change-password", json={"old_password": "first-pass", "new_password": "first-pass"}, headers=h)
            self.assertEqual(r.status_code, 422)
            self.assertEqual(r.json()["error"]["code"], "same_password")
            me = c.get("/api/auth/me", headers=h).json()["user"]
            r2 = c.patch(f"/api/users/{me['id']}", json={"password": "first-pass", "old_password": "first-pass"}, headers=h)
            self.assertEqual(r2.status_code, 422)
            self.assertEqual(r2.json()["error"]["code"], "same_password")

    # ------------------------------------------------------------------ F-09
    def test_f09_default_password_admin_must_change_first(self):
        app = make_app(admin_password="admin123")
        with TestClient(app) as c:
            r = self.login(c, password="admin123")
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.json()["user"]["must_change_password"])
            token = r.json()["token"]
            h = {"Authorization": "Bearer " + token}
            blocked = c.get("/api/apps", headers=h)
            self.assertEqual(blocked.status_code, 403)
            self.assertEqual(blocked.json()["error"]["code"], "password_change_required")
            self.assertEqual(c.get("/api/auth/me", headers=h).json()["user"]["must_change_password"], True)
            changed = c.post(
                "/api/auth/change-password",
                json={"old_password": "admin123", "new_password": "Str0ng!Pass"},
                headers=h,
            )
            self.assertEqual(changed.status_code, 200, changed.text)
            self.assertEqual(c.get("/api/auth/me", headers=h).json()["user"]["must_change_password"], False)
            self.assertEqual(c.get("/api/apps", headers=h).status_code, 200)

    def test_f09_non_default_bootstrap_password_is_not_flagged(self):
        app = make_app(admin_password="first-pass")
        with TestClient(app) as c:
            r = self.login(c)
            self.assertEqual(r.status_code, 200)
            self.assertFalse(r.json()["user"]["must_change_password"])

    # ------------------------------------------------------------------ F-10
    def test_f10_forbidden_requests_are_audited(self):
        app = make_app()
        with TestClient(app) as c:
            t = self.login(c).json()["token"]
            h = {"Authorization": "Bearer " + t}
            c.post("/api/users", json={"username": "viewer1", "password": "Viewer123"}, headers=h)
            vt = self.login(c, "viewer1", "Viewer123").json()["token"]
            vh = {"Authorization": "Bearer " + vt}
            self.assertEqual(c.get("/api/users", headers=vh).status_code, 403)
            logs = c.get("/api/audit-logs?action=access_denied", headers=h).json()["items"]
            self.assertEqual(len(logs), 1)
            self.assertEqual(logs[0]["detail"]["path"], "/api/users")
            self.assertEqual(logs[0]["detail"]["code"], "permission_denied")
            self.assertIn("viewer1", logs[0]["username"])

    def test_f10_audit_retention_prunes_old_rows(self):
        app = make_app()
        with TestClient(app) as c:
            t = self.login(c).json()["token"]
            h = {"Authorization": "Bearer " + t}
            with app.state.session_factory() as s:
                s.add(AuditLog(action="login", username="old", summary="old row", create_time=utcnow() - timedelta(days=91)))
                s.add(AuditLog(action="login", username="recent", summary="recent row", create_time=utcnow() - timedelta(days=1)))
                s.commit()
                removed = audit_service.prune_old_logs(s)
            self.assertGreaterEqual(removed, 1)
            logs = c.get("/api/audit-logs?limit=500", headers=h).json()["items"]
            self.assertNotIn("old", [x["username"] for x in logs])
            self.assertIn("recent", [x["username"] for x in logs])

    def test_f10_role_update_audit_has_before_after(self):
        app = make_app()
        with TestClient(app) as c:
            t = self.login(c).json()["token"]
            h = {"Authorization": "Bearer " + t}
            roles = c.get("/api/roles", headers=h).json()["items"]
            member = next(r for r in roles if r["name"] == "普通成员")
            before = list(member["permissions"])
            r = c.patch(f"/api/roles/{member['id']}", json={"permissions": before + ["audit.view"]}, headers=h)
            self.assertEqual(r.status_code, 200)
            logs = c.get("/api/audit-logs?action=role_update", headers=h).json()["items"]
            self.assertNotIn("audit.view", logs[0]["detail"]["before"]["permissions"])
            self.assertIn("audit.view", logs[0]["detail"]["after"]["permissions"])

    # ------------------------------------------------------------------ F-11
    def test_f11_docs_and_meta_closed_when_auth_enabled(self):
        app = make_app()
        with TestClient(app) as c:
            self.assertEqual(c.get("/api/meta").status_code, 401)
            self.assertEqual(c.get("/docs").status_code, 404)
            self.assertEqual(c.get("/openapi.json").status_code, 404)
            t = self.login(c).json()["token"]
            self.assertEqual(c.get("/api/meta", headers={"Authorization": "Bearer " + t}).status_code, 200)

    def test_f11_docs_stay_available_without_auth(self):
        app = create_app(Settings(db_path=Path(":memory:"), embedder_kind="hash", hash_dim=128))
        with TestClient(app) as c:
            self.assertEqual(c.get("/openapi.json").status_code, 200)
            self.assertEqual(c.get("/docs").status_code, 200)

    # ------------------------------------------------------------------ F-12
    def test_f12_jwt_has_audience_and_requires_it(self):
        app = make_app()
        with TestClient(app) as c:
            r = self.login(c)
            token = r.json()["access_token"]
            secret = app.state.jwt_secret
            payload = pyjwt.decode(token, secret, algorithms=["HS256"], issuer="mediankb", audience="mediankb")
            self.assertEqual(payload["aud"], "mediankb")
            no_aud = {
                "sub": r.json()["user"]["id"], "sid": payload["sid"], "type": "access",
                "iss": "mediankb", "iat": payload["iat"], "exp": payload["exp"] + 600,
            }
            bare = pyjwt.encode(no_aud, secret, algorithm="HS256")
            self.assertIsNone(auth_service.decode_access_token(bare, secret=secret))


if __name__ == "__main__":
    unittest.main(verbosity=2)
