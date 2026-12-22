"""v0.19 JWT access tokens + rotating server-side refresh tokens."""

from __future__ import annotations

import hashlib
import unittest
from datetime import timedelta
from pathlib import Path

import jwt as pyjwt
from fastapi.testclient import TestClient
from sqlalchemy import select

from mediankb import create_app
from mediankb.config import Settings
from mediankb.models import UserSession, utcnow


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


class JwtAuthTests(unittest.TestCase):
    def setUp(self):
        self.app = make_app()
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def login(self, username="admin", password="first-pass"):
        r = self.client.post("/api/auth/login", json={"username": username, "password": password})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def auth(self, token):
        return {"Authorization": f"Bearer {token}"}

    def sessions(self):
        with self.app.state.session_factory() as s:
            return s.scalars(select(UserSession)).all()

    # ------------------------------------------------------------------ claims
    def test_access_is_hs256_jwt_and_refresh_is_hashed_in_db(self):
        data = self.login()
        access = data["access_token"]
        refresh = data["refresh_token"]
        self.assertEqual(data["token"], access)  # backwards-compatible alias
        self.assertEqual(data["token_type"], "Bearer")
        self.assertEqual(data["expires_in"], 30 * 60)

        self.assertEqual(pyjwt.get_unverified_header(access)["alg"], "HS256")
        payload = pyjwt.decode(
            access, self.app.state.jwt_secret, algorithms=["HS256"], issuer="mediankb", audience="mediankb"
        )
        self.assertEqual(payload["sub"], data["user"]["id"])
        self.assertEqual(payload["type"], "access")
        self.assertEqual(payload["iss"], "mediankb")
        self.assertEqual(payload["exp"] - payload["iat"], 30 * 60)
        self.assertTrue(payload["sid"])
        self.assertTrue(payload["jti"])

        rows = self.sessions()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].id, payload["sid"])
        self.assertEqual(rows[0].refresh_hash, hashlib.sha256(refresh.encode()).hexdigest())
        self.assertNotEqual(rows[0].refresh_hash, refresh)
        self.assertEqual(rows[0].user_id, data["user"]["id"])

        self.assertEqual(self.client.get("/api/auth/me", headers=self.auth(access)).status_code, 200)
        # Refresh tokens are opaque, not JWTs: they cannot be used as Bearer tokens.
        self.assertEqual(self.client.get("/api/auth/me", headers=self.auth(refresh)).status_code, 401)

    # ------------------------------------------------------------------ refresh
    def test_refresh_rotates_token_and_old_one_stops_working(self):
        first = self.login()
        old_access, old_refresh = first["access_token"], first["refresh_token"]

        r = self.client.post("/api/auth/refresh", json={"refresh_token": old_refresh})
        self.assertEqual(r.status_code, 200, r.text)
        second = r.json()
        self.assertTrue(second["access_token"])
        self.assertNotEqual(second["access_token"], old_access)
        self.assertNotEqual(second["refresh_token"], old_refresh)
        self.assertEqual(second["user"]["id"], first["user"]["id"])
        self.assertEqual(second["token_type"], "Bearer")
        self.assertEqual(second["expires_in"], 30 * 60)

        # Same session family (sid unchanged) so the old access JWT is still accepted until expiry.
        old_payload = pyjwt.decode(old_access, self.app.state.jwt_secret, algorithms=["HS256"], issuer="mediankb", audience="mediankb")
        new_payload = pyjwt.decode(second["access_token"], self.app.state.jwt_secret, algorithms=["HS256"], issuer="mediankb", audience="mediankb")
        self.assertEqual(old_payload["sid"], new_payload["sid"])
        self.assertNotEqual(old_payload["jti"], new_payload["jti"])
        self.assertEqual(self.client.get("/api/auth/me", headers=self.auth(old_access)).status_code, 200)

        # The rotated-out refresh token is dead; the new one works.
        reused = self.client.post("/api/auth/refresh", json={"refresh_token": old_refresh})
        self.assertEqual(reused.status_code, 401)
        self.assertEqual(reused.json()["error"]["code"], "invalid_refresh_token")
        again = self.client.post("/api/auth/refresh", json={"refresh_token": second["refresh_token"]})
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(len(self.sessions()), 1)

        # Garbage / wrong-type tokens are rejected.
        self.assertEqual(self.client.post("/api/auth/refresh", json={"refresh_token": "not-a-token"}).status_code, 401)
        wrong_type = self.client.post("/api/auth/refresh", json={"refresh_token": second["access_token"]})
        self.assertEqual(wrong_type.status_code, 401)

    # ------------------------------------------------------------------ logout
    def test_logout_revokes_access_and_refresh_immediately(self):
        data = self.login()
        access, refresh = data["access_token"], data["refresh_token"]
        self.assertEqual(self.client.post("/api/auth/logout", headers=self.auth(access)).status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me", headers=self.auth(access)).status_code, 401)
        self.assertEqual(self.client.get("/api/apps", headers=self.auth(access)).status_code, 401)
        self.assertEqual(self.client.post("/api/auth/refresh", json={"refresh_token": refresh}).status_code, 401)
        self.assertEqual(self.sessions(), [])

    # ------------------------------------------------------------------ expiry
    def test_expired_tampered_and_wrong_type_access_tokens_are_rejected(self):
        data = self.login()
        access = data["access_token"]
        payload = pyjwt.decode(access, self.app.state.jwt_secret, algorithms=["HS256"], issuer="mediankb", audience="mediankb")
        secret = self.app.state.jwt_secret

        expired = dict(payload, exp=payload["iat"] - 10)
        self.assertEqual(
            self.client.get("/api/auth/me", headers=self.auth(pyjwt.encode(expired, secret, algorithm="HS256"))).status_code,
            401,
        )
        tampered = access[:-2] + ("aa" if not access.endswith("aa") else "bb")
        self.assertEqual(self.client.get("/api/auth/me", headers=self.auth(tampered)).status_code, 401)
        wrong_type = dict(payload, type="refresh")
        self.assertEqual(
            self.client.get("/api/auth/me", headers=self.auth(pyjwt.encode(wrong_type, secret, algorithm="HS256"))).status_code,
            401,
        )
        self.assertEqual(
            self.client.get("/api/auth/me", headers=self.auth(pyjwt.encode(payload, "other-secret", algorithm="HS256"))).status_code,
            401,
        )
        # Original access token still works.
        self.assertEqual(self.client.get("/api/auth/me", headers=self.auth(access)).status_code, 200)

    def test_expired_refresh_session_rejects_both_tokens(self):
        data = self.login()
        access, refresh = data["access_token"], data["refresh_token"]
        with self.app.state.session_factory() as s:
            row = s.scalars(select(UserSession)).one()
            row.expires_at = utcnow() - timedelta(seconds=1)
            s.commit()
        self.assertEqual(self.client.get("/api/auth/me", headers=self.auth(access)).status_code, 401)
        r = self.client.post("/api/auth/refresh", json={"refresh_token": refresh})
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.json()["error"]["code"], "invalid_refresh_token")

    # ------------------------------------------------------------------ revocation
    def test_disable_and_password_reset_revoke_refresh_tokens(self):
        admin = self.login()
        ah = self.auth(admin["access_token"])
        user = self.client.post(
            "/api/users", json={"username": "eve", "password": "Secret123"}, headers=ah
        ).json()
        eve1 = self.login("eve", "Secret123")
        eve2 = self.login("eve", "Secret123")

        self.client.post(
            "/api/auth/change-password",
            json={"old_password": "Secret123", "new_password": "Secret456"},
            headers=self.auth(eve1["access_token"]),
        )
        # Current session stays; the other session's access + refresh are revoked.
        self.assertEqual(self.client.get("/api/auth/me", headers=self.auth(eve1["access_token"])).status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me", headers=self.auth(eve2["access_token"])).status_code, 401)
        self.assertEqual(
            self.client.post("/api/auth/refresh", json={"refresh_token": eve2["refresh_token"]}).status_code, 401
        )

        # Admin password reset revokes remaining sessions.
        self.client.patch(f"/api/users/{user['id']}", json={"password": "Secret789"}, headers=ah)
        self.assertEqual(self.client.get("/api/auth/me", headers=self.auth(eve1["access_token"])).status_code, 401)
        self.assertEqual(
            self.client.post("/api/auth/refresh", json={"refresh_token": eve1["refresh_token"]}).status_code, 401
        )

        # Disabling a user blocks both access and refresh.
        eve3 = self.login("eve", "Secret789")
        self.client.patch(f"/api/users/{user['id']}", json={"enabled": False}, headers=ah)
        self.assertEqual(self.client.get("/api/auth/me", headers=self.auth(eve3["access_token"])).status_code, 401)
        self.assertEqual(
            self.client.post("/api/auth/refresh", json={"refresh_token": eve3["refresh_token"]}).status_code, 401
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
