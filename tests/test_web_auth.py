"""
Tests unitaires pour l'authentification OIDC, la sécurité (PKCE, cookies, liste blanche, CSRF, CSP),
les services web et le gestionnaire HTTP api/index.py.
Exécutable hors ligne :
    python -m unittest tests/test_web_auth.py
"""

import asyncio
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import time
import types
import unittest
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import api.index as web_mod
import gkeep_to_ourgroceries.auth as auth_mod
import gkeep_to_ourgroceries.keep as keep_mod
import gkeep_to_ourgroceries.sync_service as sync_mod


class _FakeSocket:
    def __init__(self, raw_request: bytes):
        self._rfile = io.BytesIO(raw_request)
        self._wfile = io.BytesIO()

    def makefile(self, mode: str, *args, **kwargs):
        if "r" in mode:
            return self._rfile
        return self._wfile

    def sendall(self, data: bytes) -> None:
        self._wfile.write(data)


def _invoke_web_handler(
    method: str,
    path: str,
    headers: dict[str, str] | None = None,
    body: bytes = b"",
) -> tuple[int, dict[str, str], list[str], bytes]:
    header_lines = [f"{method} {path} HTTP/1.1", "Host: localhost:8000"]
    hdrs = dict(headers or {})
    if body and "Content-Length" not in hdrs:
        hdrs["Content-Length"] = str(len(body))
    for k, v in hdrs.items():
        header_lines.append(f"{k}: {v}")
    raw_req = ("\r\n".join(header_lines) + "\r\n\r\n").encode("utf-8") + body

    sock = _FakeSocket(raw_req)

    class _SilentHandler(web_mod.handler):
        def log_message(self, format, *args):
            return

    _SilentHandler(sock, ("127.0.0.1", 54321), None)
    raw_resp = sock._wfile.getvalue()
    head_bytes, _, resp_body = raw_resp.partition(b"\r\n\r\n")
    head_lines = head_bytes.decode("iso-8859-1").split("\r\n")
    status_code = int(head_lines[0].split(" ", 2)[1])
    resp_headers: dict[str, str] = {}
    set_cookies: list[str] = []
    for line in head_lines[1:]:
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        clean_k = k.strip().lower()
        clean_v = v.strip()
        if clean_k == "set-cookie":
            set_cookies.append(clean_v)
        resp_headers[clean_k] = clean_v
    return status_code, resp_headers, set_cookies, resp_body


class TestTokensAndSessionSecurity(unittest.TestCase):
    def setUp(self):
        self.secret = b"0123456789abcdef0123456789abcdef_secret"

    def test_sign_verify_tamper_expiry_and_domain_separation(self):
        now = 1_700_000_000.0
        token = auth_mod.sign_token(
            {"email": "user@gmail.com", "iat": now, "exp": now + 600},
            self.secret,
            purpose="session",
        )
        verified = auth_mod.verify_token(token, self.secret, purpose="session", now=now + 10)
        self.assertIsNotNone(verified)
        self.assertEqual(verified["email"], "user@gmail.com")

        # Domain separation: oauth-state token cannot be accepted as session
        self.assertIsNone(auth_mod.verify_token(token, self.secret, purpose="oauth-state", now=now + 10))

        # Tampering rejected
        parts = token.split(".")
        tampered = f"{parts[0]}.{parts[1]}.{'A' * len(parts[2])}"
        self.assertIsNone(auth_mod.verify_token(tampered, self.secret, purpose="session", now=now + 10))

        # Expired rejected
        self.assertIsNone(auth_mod.verify_token(token, self.secret, purpose="session", now=now + 601))

    def test_get_session_secret_fail_closed(self):
        with patch.dict(os.environ, {"SESSION_SECRET": ""}, clear=False):
            with self.assertRaises(auth_mod.AuthConfigError):
                auth_mod.get_session_secret()

        with patch.dict(os.environ, {"SESSION_SECRET": "too-short-secret"}, clear=False):
            with self.assertRaises(auth_mod.AuthConfigError):
                auth_mod.get_session_secret()

    def test_whitelist_parsing_fail_closed_and_immediate_revocation(self):
        allowed = auth_mod.parse_allowed_emails("Alice@gmail.com; bob@example.com,\n")
        self.assertEqual(allowed, {"alice@gmail.com", "bob@example.com"})
        self.assertTrue(auth_mod.is_email_allowed("  ALICE@gmail.com ", allowed))
        self.assertFalse(auth_mod.is_email_allowed("mallory@gmail.com", allowed))
        self.assertFalse(auth_mod.is_email_allowed("alice@gmail.com", set()))

        token, _ = auth_mod.create_session_token(
            "alice@gmail.com", "Alice", "", self.secret, ttl=3600
        )
        headers = {"Cookie": f"gkeep_session={token}"}

        # Allowed -> active session
        sess = auth_mod.get_authenticated_session(
            headers, self.secret, allowed_emails={"alice@gmail.com"}, is_https=False
        )
        self.assertIsNotNone(sess)
        self.assertEqual(sess["email"], "alice@gmail.com")

        # Removed from whitelist -> immediate revocation
        revoked = auth_mod.get_authenticated_session(
            headers, self.secret, allowed_emails={"bob@example.com"}, is_https=False
        )
        self.assertIsNone(revoked)


class TestOidcPkceAndCsrf(unittest.TestCase):
    def setUp(self):
        self.secret = b"0123456789abcdef0123456789abcdef_secret"
        self.config = {
            "issuer_url": "https://accounts.google.com",
            "provider_name": "Google",
            "client_id": "client-123.apps.googleusercontent.com",
            "client_secret": "client-secret-xyz",
            "allowed_emails": {"allowed@gmail.com"},
            "session_secret": self.secret,
            "session_ttl": 3600,
            "base_url": "https://app.example.com",
            "redirect_uri": "https://app.example.com/auth/callback",
            "is_https": True,
        }
        self.discovery = {
            "issuer": "https://accounts.google.com",
            "authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth",
            "token_endpoint": "https://oauth2.googleapis.com/token",
            "jwks_uri": "https://www.googleapis.com/oauth2/v3/certs",
        }

    def test_pkce_and_authorization_redirect(self):
        verifier, challenge = auth_mod.generate_pkce_pair()
        expected_challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
            .rstrip(b"=")
            .decode("ascii")
        )
        self.assertEqual(challenge, expected_challenge)

        redirect_url, state_cookie = auth_mod.build_authorization_redirect(
            self.config, self.discovery
        )
        parsed = urlparse(redirect_url)
        qs = parse_qs(parsed.query)
        self.assertEqual(qs["response_type"], ["code"])
        self.assertEqual(qs["code_challenge_method"], ["S256"])
        self.assertEqual(qs["scope"], ["openid email profile"])
        self.assertEqual(qs["prompt"], ["select_account"])
        self.assertEqual(qs["redirect_uri"], ["https://app.example.com/auth/callback"])

        state_data = auth_mod.verify_token(state_cookie, self.secret, purpose="oauth-state")
        self.assertIsNotNone(state_data)
        self.assertEqual(qs["state"][0], state_data["state"])
        self.assertEqual(qs["nonce"][0], state_data["nonce"])

    def test_complete_oidc_login_checks_state_email_verified_and_whitelist(self):
        redirect_url, state_cookie = auth_mod.build_authorization_redirect(
            self.config, self.discovery
        )
        qs = parse_qs(urlparse(redirect_url).query)
        state = qs["state"][0]
        nonce = qs["nonce"][0]

        # Valid login
        with (
            patch.object(
                auth_mod,
                "exchange_code_for_tokens",
                return_value={"id_token": "fake.jwt.token", "access_token": "at"},
            ),
            patch.object(
                auth_mod,
                "verify_id_token",
                return_value={
                    "sub": "sub-1",
                    "email": "Allowed@gmail.com",
                    "email_verified": True,
                    "name": "Allowed User",
                    "nonce": nonce,
                },
            ),
        ):
            user = auth_mod.complete_oidc_login(
                code="auth-code",
                state=state,
                state_cookie_value=state_cookie,
                config=self.config,
                discovery=self.discovery,
            )
        self.assertEqual(user["email"], "allowed@gmail.com")
        self.assertEqual(user["name"], "Allowed User")

        # Invalid state
        with self.assertRaises(ValueError):
            auth_mod.complete_oidc_login(
                code="auth-code",
                state="wrong-state",
                state_cookie_value=state_cookie,
                config=self.config,
                discovery=self.discovery,
            )

        # email_verified must be strict boolean True (reject False and string "true")
        for bad_verified in (False, "true", None):
            with (
                patch.object(
                    auth_mod,
                    "exchange_code_for_tokens",
                    return_value={"id_token": "fake.jwt.token"},
                ),
                patch.object(
                    auth_mod,
                    "verify_id_token",
                    return_value={
                        "sub": "sub-1",
                        "email": "allowed@gmail.com",
                        "email_verified": bad_verified,
                        "nonce": nonce,
                    },
                ),
            ):
                with self.assertRaises(auth_mod.AuthForbiddenError):
                    auth_mod.complete_oidc_login(
                        code="auth-code",
                        state=state,
                        state_cookie_value=state_cookie,
                        config=self.config,
                        discovery=self.discovery,
                    )

        # Email not in whitelist -> AuthForbiddenError
        with (
            patch.object(
                auth_mod,
                "exchange_code_for_tokens",
                return_value={"id_token": "fake.jwt.token"},
            ),
            patch.object(
                auth_mod,
                "verify_id_token",
                return_value={
                    "sub": "sub-2",
                    "email": "intruder@gmail.com",
                    "email_verified": True,
                    "nonce": nonce,
                },
            ),
        ):
            with self.assertRaises(auth_mod.AuthForbiddenError):
                auth_mod.complete_oidc_login(
                    code="auth-code",
                    state=state,
                    state_cookie_value=state_cookie,
                    config=self.config,
                    discovery=self.discovery,
                )

    def test_verify_id_token_checks_nonce(self):
        fake_jwt = types.SimpleNamespace(
            PyJWKClient=lambda *a, **kw: types.SimpleNamespace(
                get_signing_key_from_jwt=lambda tok: types.SimpleNamespace(key="pub-key")
            ),
            decode=lambda *a, **kw: {
                "iss": "https://accounts.google.com",
                "aud": "cid",
                "sub": "123",
                "nonce": "expected-nonce",
                "exp": 9_999_999_999,
                "iat": 1_700_000_000,
            },
        )
        with patch.object(auth_mod, "jwt", fake_jwt):
            claims = auth_mod.verify_id_token(
                "tok", "https://jwks", "https://accounts.google.com", "cid", "expected-nonce"
            )
            self.assertEqual(claims["sub"], "123")
            with self.assertRaises(ValueError):
                auth_mod.verify_id_token(
                    "tok", "https://jwks", "https://accounts.google.com", "cid", "wrong-nonce"
                )

    def test_csrf_and_security_headers(self):
        session = {"csrf": "csrf-token-123"}
        origin = "https://app.example.com"
        self.assertTrue(
            auth_mod.verify_csrf_request(
                {"X-CSRF-Token": "csrf-token-123", "Origin": origin, "Sec-Fetch-Site": "same-origin"},
                session,
                origin,
            )
        )
        self.assertFalse(auth_mod.verify_csrf_request({}, session, origin))
        self.assertFalse(
            auth_mod.verify_csrf_request(
                {"X-CSRF-Token": "csrf-token-123", "Origin": "https://evil.example"},
                session,
                origin,
            )
        )
        self.assertFalse(
            auth_mod.verify_csrf_request(
                {"X-CSRF-Token": "csrf-token-123", "Sec-Fetch-Site": "cross-site"},
                session,
                origin,
            )
        )

        https_headers = dict(auth_mod.build_security_headers(is_https=True, csp_nonce="abc"))
        self.assertEqual(https_headers["X-Frame-Options"], "DENY")
        self.assertIn("nonce-abc", https_headers["Content-Security-Policy"])
        self.assertIn("frame-ancestors 'none'", https_headers["Content-Security-Policy"])
        self.assertIn("Strict-Transport-Security", https_headers)

        http_headers = dict(auth_mod.build_security_headers(is_https=False, csp_nonce="abc"))
        self.assertNotIn("Strict-Transport-Security", http_headers)


class TestWebServices(unittest.TestCase):
    def setUp(self):
        keep_mod._KEEP_CACHE.update({"email": None, "master_token": None, "client": None})

    def tearDown(self):
        keep_mod._KEEP_CACHE.update({"email": None, "master_token": None, "client": None})

    def test_overview_sandbox_quick_add_and_cleanup(self):
        class FakeOG:
            def __init__(self, user, password):
                self.login = AsyncMock()
                self.get_list_items = AsyncMock(
                    return_value={
                        "list": {
                            "name": "Courses",
                            "items": [
                                {"id": "1", "value": "Tomates", "crossedOff": False},
                                {"id": "2", "value": "Lait Lactel", "crossedOffAt": 1700000002000},
                                {"id": "3", "value": "Beurre", "crossedOffAt": 1700000001000},
                            ],
                        }
                    }
                )
                self.toggle_item_crossed_off = AsyncMock()
                self.add_item_to_list = AsyncMock()
                self.remove_item_from_list = AsyncMock()

        fake_og_instances = []

        def _make_og(u, p):
            inst = FakeOG(u, p)
            fake_og_instances.append(inst)
            return inst

        fake_note = types.SimpleNamespace(
            id="note-1",
            server_id="srv-1",
            title="Courses",
            trashed=False,
            deleted=False,
            archived=False,
            collaborators=None,
            unchecked=[types.SimpleNamespace(id="i1", text="Pain", server_id="is1")],
        )
        fake_keep_client = types.SimpleNamespace(all=lambda: [fake_note], authenticate=lambda e, t: None)
        fake_gkeep = types.SimpleNamespace(Keep=lambda: fake_keep_client)

        env = {
            "GOOGLE_KEEP_EMAIL": "keep-user@gmail.com",
            "GOOGLE_KEEP_MASTER_TOKEN": "aas_et/SUPER_SECRET_KEEP_TOKEN",
            "GOOGLE_KEEP_NOTE_ID": "note-1",
            "OG_USERNAME": "og@example.com",
            "OG_PASSWORD": "SUPER_SECRET_OG_PASSWORD",
            "OG_LIST_ID": "og-list-1",
            "GEMINI_API_KEY": "",
            "CRON_SECRET": "SUPER_SECRET_CRON",
            "SESSION_SECRET": "SUPER_SECRET_SESSION_0123456789ABCDEF",
            "OAUTH_CLIENT_SECRET": "SUPER_SECRET_OAUTH",
        }

        with (
            patch.object(keep_mod, "gkeepapi", fake_gkeep),
            patch.object(sync_mod, "OurGroceries", _make_og),
            patch.dict(os.environ, env, clear=False),
        ):
            overview = asyncio.run(sync_mod.get_dashboard_overview())
            serialized = json.dumps(overview)
            for secret in (
                "SUPER_SECRET_KEEP_TOKEN",
                "SUPER_SECRET_OG_PASSWORD",
                "SUPER_SECRET_CRON",
                "SUPER_SECRET_SESSION",
                "SUPER_SECRET_OAUTH",
            ):
                self.assertNotIn(secret, serialized)
            self.assertTrue(overview["keep"]["ok"])
            self.assertTrue(overview["ourgroceries"]["ok"])
            self.assertEqual(overview["ourgroceries"]["active_count"], 1)
            self.assertEqual(overview["ourgroceries"]["crossed_off_count"], 2)

            # Sandbox test_match_phrase does not mutate OurGroceries
            sandbox = asyncio.run(sync_mod.test_match_phrase("du lait"))
            self.assertEqual(sandbox["ourgroceries_name"], "Lait Lactel")
            self.assertEqual(sandbox["action"], "uncrossed_existing")
            fake_og_instances[-1].toggle_item_crossed_off.assert_not_awaited()
            fake_og_instances[-1].add_item_to_list.assert_not_awaited()

            # quick_add_item mutates OurGroceries
            added = asyncio.run(sync_mod.quick_add_item("du lait"))
            self.assertEqual(added["action"], "uncrossed_existing")
            fake_og_instances[-1].toggle_item_crossed_off.assert_awaited_once_with(
                list_id="og-list-1", item_id="2", cross_off=False
            )

            # cleanup dry_run=True vs False
            prev = asyncio.run(sync_mod.cleanup_ourgroceries_crossed_off(keep_count=1, dry_run=True))
            self.assertEqual(prev["delete_count"], 1)
            self.assertEqual(prev["items_to_delete"][0]["id"], "3")
            fake_og_instances[-1].remove_item_from_list.assert_not_awaited()

            applied = asyncio.run(sync_mod.cleanup_ourgroceries_crossed_off(keep_count=1, dry_run=False))
            self.assertEqual(applied["delete_count"], 1)
            fake_og_instances[-1].remove_item_from_list.assert_awaited_once_with("og-list-1", "3")


class TestWebHttpHandler(unittest.TestCase):
    def setUp(self):
        self.secret = "0123456789abcdef0123456789abcdef_secret"
        self.env = {
            "OAUTH_ISSUER_URL": "https://accounts.google.com",
            "OAUTH_PROVIDER_NAME": "Google",
            "OAUTH_CLIENT_ID": "client-id",
            "OAUTH_CLIENT_SECRET": "client-secret",
            "OAUTH_ALLOWED_EMAILS": "user@gmail.com",
            "SESSION_SECRET": self.secret,
            "APP_BASE_URL": "http://localhost:8000",
        }

    def test_unauthenticated_login_page_and_api_401(self):
        with patch.dict(os.environ, {"SESSION_SECRET": "", "OAUTH_CLIENT_ID": ""}, clear=False):
            status, headers, _, body = _invoke_web_handler("GET", "/")
            self.assertEqual(status, 503)
            self.assertIn("Configuration requise", body.decode("utf-8"))
            self.assertEqual(headers["x-frame-options"], "DENY")

        with patch.dict(os.environ, self.env, clear=False):
            status, headers, _, body = _invoke_web_handler("GET", "/")
            self.assertEqual(status, 200)
            self.assertIn("/auth/login", body.decode("utf-8"))
            self.assertIn("frame-ancestors 'none'", headers["content-security-policy"])

            status_api, _, _, body_api = _invoke_web_handler("GET", "/api/web/overview")
            self.assertEqual(status_api, 401)
            self.assertEqual(json.loads(body_api)["status"], "unauthorized")

    def test_authenticated_csrf_sync_logout_and_forbidden_callback(self):
        with patch.dict(os.environ, self.env, clear=False):
            token, sess = auth_mod.create_session_token(
                "user@gmail.com", "User", "", self.secret.encode("utf-8"), ttl=3600
            )
            cookie_hdr = f"gkeep_session={token}"

            # Missing CSRF -> 403
            st_no_csrf, _, _, _ = _invoke_web_handler(
                "POST",
                "/api/web/sync",
                headers={"Cookie": cookie_hdr, "Origin": "http://localhost:8000"},
                body=b'{"dry_run": true}',
            )
            self.assertEqual(st_no_csrf, 403)

            # Valid session + CSRF -> 200
            with patch.object(
                web_mod,
                "sync_keep_to_groceries",
                AsyncMock(return_value={"status": "ok", "dry_run": True, "items": []}),
            ) as mock_sync:
                st_ok, _, _, body_ok = _invoke_web_handler(
                    "POST",
                    "/api/web/sync",
                    headers={
                        "Cookie": cookie_hdr,
                        "Origin": "http://localhost:8000",
                        "X-CSRF-Token": sess["csrf"],
                    },
                    body=b'{"dry_run": true}',
                )
            self.assertEqual(st_ok, 200)
            mock_sync.assert_awaited_once_with(dry_run=True)
            self.assertEqual(json.loads(body_ok)["status"], "ok")

            # Logout clears cookie
            st_out, _, set_cookies, _ = _invoke_web_handler(
                "POST",
                "/auth/logout",
                headers={
                    "Cookie": cookie_hdr,
                    "Origin": "http://localhost:8000",
                    "X-CSRF-Token": sess["csrf"],
                },
                body=b"{}",
            )
            self.assertEqual(st_out, 200)
            self.assertTrue(any("gkeep_session=;" in c and "Max-Age=0" in c for c in set_cookies))

            # Forbidden callback -> 403 and clears oauth state cookie
            with patch.object(
                web_mod,
                "complete_oidc_login",
                side_effect=auth_mod.AuthForbiddenError("Accès refusé"),
            ):
                st_forb, _, forb_cookies, forb_body = _invoke_web_handler(
                    "GET",
                    "/auth/callback?code=c&state=s",
                )
            self.assertEqual(st_forb, 403)
            self.assertIn("Accès refusé", forb_body.decode("utf-8"))
            self.assertTrue(any("gkeep_oauth=;" in c and "Max-Age=0" in c for c in forb_cookies))

    def test_cron_sync_route_on_unified_handler(self):
        with patch.dict(os.environ, {"CRON_SECRET": "cron-secret-123"}, clear=False):
            st_unauth, _, _, body_unauth = _invoke_web_handler("GET", "/api/sync?dry_run=1")
            self.assertEqual(st_unauth, 401)
            self.assertEqual(json.loads(body_unauth)["status"], "error")

            with patch.object(
                web_mod,
                "sync_keep_to_groceries",
                AsyncMock(return_value={"status": "ok", "source": "google_keep", "dry_run": True}),
            ) as mock_sync:
                st_ok, _, _, body_ok = _invoke_web_handler(
                    "GET",
                    "/api/sync?dry_run=1",
                    headers={"Authorization": "Bearer cron-secret-123"},
                )
            self.assertEqual(st_ok, 200)
            mock_sync.assert_awaited_once_with(dry_run=True, keep_crossed_off=None)
            self.assertEqual(json.loads(body_ok)["source"], "google_keep")


if __name__ == "__main__":
    unittest.main()
