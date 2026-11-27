"""Point d'entrée HTTP unique pour Vercel Serverless Functions (UI web, OIDC et /api/sync)."""

import asyncio
from http.server import BaseHTTPRequestHandler
import json
from typing import Any
from urllib.parse import parse_qs, urlparse

from gkeep_to_ourgroceries.auth import (
    AuthConfigError,
    AuthForbiddenError,
    OAUTH_STATE_TTL_SECONDS,
    build_authorization_redirect,
    build_clear_cookie,
    build_security_headers,
    build_set_cookie,
    complete_oidc_login,
    create_session_token,
    discover_oidc_provider,
    generate_csp_nonce,
    get_auth_config,
    get_authenticated_session,
    get_login_ui_context,
    oauth_cookie_name,
    parse_cookies,
    session_cookie_name,
    verify_csrf_request,
)
from gkeep_to_ourgroceries.config import DEFAULT_KEEP_CROSSED_OFF
from gkeep_to_ourgroceries.sync_service import (
    cleanup_ourgroceries_crossed_off,
    get_dashboard_overview,
    is_authorized,
    quick_add_item,
    sync_keep_to_groceries,
    test_match_phrase,
)
from gkeep_to_ourgroceries.web_ui import render_dashboard_page, render_login_page

MAX_JSON_BODY_BYTES = 16384

_ERROR_MESSAGES = {
    "oauth_denied": "Authentification annulée ou refusée par le fournisseur d'identité.",
    "oauth_state": "Session OAuth2 expirée ou invalide. Veuillez relancer la connexion.",
    "forbidden": "Accès refusé : votre adresse e-mail n'est pas dans la liste blanche.",
    "oauth_error": "Erreur lors de l'authentification OAuth2 / OIDC.",
}


class _PayloadTooLargeError(ValueError):
    """Erreur interne pour signaler un corps JSON dépassant la limite autorisée."""


class handler(BaseHTTPRequestHandler):
    """Gestionnaire HTTP unique pour `/`, `/auth/*`, `/api/web/*` et `/api/sync`."""

    def _resolve_route(self) -> tuple[str, dict[str, list[str]]]:
        parsed = urlparse(self.path)
        query_params = parse_qs(parsed.query)
        raw_path = parsed.path or "/"
        route = "/" + raw_path.lstrip("/")
        if len(route) > 1:
            route = route.rstrip("/")
        return route, query_params

    def _read_json_body(self) -> dict[str, Any]:
        raw_len = (self.headers.get("Content-Length") or "").strip()
        if not raw_len:
            return {}
        try:
            content_len = int(raw_len)
        except ValueError as err:
            raise ValueError("En-tête Content-Length invalide.") from err
        if content_len < 0:
            raise ValueError("En-tête Content-Length invalide.")
        if content_len > MAX_JSON_BODY_BYTES:
            raise _PayloadTooLargeError("Corps de requête trop volumineux.")
        if content_len == 0:
            return {}

        raw_bytes = self.rfile.read(content_len)
        try:
            decoded = json.loads(raw_bytes.decode("utf-8"))
        except Exception as err:
            raise ValueError("Corps JSON invalide.") from err
        if not isinstance(decoded, dict):
            raise ValueError("Un objet JSON est attendu.")
        return decoded

    def _send_html(
        self,
        status_code: int,
        html_body: str,
        is_https: bool,
        csp_nonce: str,
        extra_headers: list[tuple[str, str]] | None = None,
    ) -> None:
        encoded = html_body.encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        for key, value in build_security_headers(is_https=is_https, csp_nonce=csp_nonce):
            self.send_header(key, value)
        for key, value in extra_headers or []:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(encoded)

    def _send_json(
        self,
        status_code: int,
        payload: dict[str, Any],
        is_https: bool = False,
        extra_headers: list[tuple[str, str]] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        for key, value in build_security_headers(is_https=is_https, csp_nonce=None):
            self.send_header(key, value)
        for key, value in extra_headers or []:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _send_redirect(
        self,
        location: str,
        is_https: bool,
        extra_headers: list[tuple[str, str]] | None = None,
    ) -> None:
        self.send_response(302)
        self.send_header("Location", location)
        for key, value in build_security_headers(is_https=is_https, csp_nonce=None):
            self.send_header(key, value)
        for key, value in extra_headers or []:
            self.send_header(key, value)
        self.end_headers()

    def _handle_cron_sync(self, query_params: dict[str, list[str]], is_https: bool) -> None:
        """Gère GET/POST /api/sync, protégé exclusivement par CRON_SECRET."""
        if not is_authorized(self.headers):
            self._send_json(
                401,
                {
                    "status": "error",
                    "message": "Non autorisé : CRON_SECRET invalide ou manquant.",
                },
                is_https=is_https,
            )
            return

        dry_run = query_params.get("dry_run", ["0"])[0].lower() in ("1", "true", "yes")
        keep_crossed_off: int | None = None
        if "keep_crossed_off" in query_params:
            raw_keep = query_params["keep_crossed_off"][0].strip()
            if raw_keep:
                try:
                    keep_crossed_off = int(raw_keep)
                except ValueError:
                    self._send_json(
                        400,
                        {
                            "status": "config_error",
                            "message": f"Paramètre keep_crossed_off invalide : '{raw_keep}'.",
                        },
                        is_https=is_https,
                    )
                    return

        try:
            payload = asyncio.run(
                sync_keep_to_groceries(
                    dry_run=dry_run,
                    keep_crossed_off=keep_crossed_off,
                )
            )
            self._send_json(200, payload, is_https=is_https)
        except ValueError as cfg_err:
            self._send_json(
                400,
                {
                    "status": "config_error",
                    "message": str(cfg_err),
                },
                is_https=is_https,
            )
        except Exception as exc:
            self._send_json(
                500,
                {
                    "status": "error",
                    "message": f"Erreur lors de la synchronisation : {str(exc)}",
                },
                is_https=is_https,
            )

    def _require_api_auth(
        self, require_csrf: bool
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        ctx = get_login_ui_context(self.headers)
        try:
            config = get_auth_config(self.headers)
        except AuthConfigError as cfg_err:
            self._send_json(
                503,
                {"status": "config_error", "message": str(cfg_err)},
                is_https=ctx["is_https"],
            )
            return None, None

        session = get_authenticated_session(
            self.headers,
            secret=config["session_secret"],
            allowed_emails=config["allowed_emails"],
            is_https=config["is_https"],
        )
        if session is None:
            self._send_json(
                401,
                {"status": "unauthorized", "message": "Authentification requise."},
                is_https=config["is_https"],
            )
            return None, None

        if require_csrf and not verify_csrf_request(
            self.headers, session=session, expected_origin=config["base_url"]
        ):
            self._send_json(
                403,
                {"status": "forbidden", "message": "Jeton CSRF ou origine invalide."},
                is_https=config["is_https"],
            )
            return None, None

        return config, session

    def do_GET(self) -> None:
        route, query_params = self._resolve_route()
        ctx = get_login_ui_context(self.headers)

        if route == "/api/sync":
            self._handle_cron_sync(query_params, is_https=ctx["is_https"])
            return

        nonce = generate_csp_nonce()

        if route == "/":
            try:
                config = get_auth_config(self.headers)
            except AuthConfigError as cfg_err:
                self._send_html(
                    503,
                    render_login_page(
                        nonce,
                        provider_name=ctx["provider_name"],
                        config_error=str(cfg_err),
                    ),
                    is_https=ctx["is_https"],
                    csp_nonce=nonce,
                )
                return

            session = get_authenticated_session(
                self.headers,
                secret=config["session_secret"],
                allowed_emails=config["allowed_emails"],
                is_https=config["is_https"],
            )
            if session is not None:
                self._send_html(
                    200,
                    render_dashboard_page(nonce, session),
                    is_https=config["is_https"],
                    csp_nonce=nonce,
                )
                return

            err_code = query_params.get("error", [""])[0]
            err_msg = _ERROR_MESSAGES.get(err_code, "")
            self._send_html(
                200,
                render_login_page(
                    nonce,
                    provider_name=config["provider_name"],
                    error_message=err_msg,
                ),
                is_https=config["is_https"],
                csp_nonce=nonce,
            )
            return

        if route == "/auth/login":
            try:
                config = get_auth_config(self.headers)
            except AuthConfigError as cfg_err:
                self._send_html(
                    503,
                    render_login_page(
                        nonce,
                        provider_name=ctx["provider_name"],
                        config_error=str(cfg_err),
                    ),
                    is_https=ctx["is_https"],
                    csp_nonce=nonce,
                )
                return

            try:
                discovery = discover_oidc_provider(config["issuer_url"])
                redirect_url, state_cookie = build_authorization_redirect(config, discovery)
            except Exception as exc:
                self._send_html(
                    502,
                    render_login_page(
                        nonce,
                        provider_name=config["provider_name"],
                        error_message=f"Impossible de joindre le fournisseur d'identité : {exc}",
                    ),
                    is_https=config["is_https"],
                    csp_nonce=nonce,
                )
                return

            set_oauth_cookie = build_set_cookie(
                oauth_cookie_name(config["is_https"]),
                state_cookie,
                max_age=OAUTH_STATE_TTL_SECONDS,
                is_https=config["is_https"],
            )
            self._send_redirect(
                redirect_url,
                is_https=config["is_https"],
                extra_headers=[("Set-Cookie", set_oauth_cookie)],
            )
            return

        if route == "/auth/callback":
            try:
                config = get_auth_config(self.headers)
            except AuthConfigError as cfg_err:
                self._send_html(
                    503,
                    render_login_page(
                        nonce,
                        provider_name=ctx["provider_name"],
                        config_error=str(cfg_err),
                    ),
                    is_https=ctx["is_https"],
                    csp_nonce=nonce,
                )
                return

            clear_oauth = (
                "Set-Cookie",
                build_clear_cookie(oauth_cookie_name(config["is_https"]), config["is_https"]),
            )
            oauth_error = query_params.get("error", [""])[0]
            if oauth_error:
                err_key = "oauth_denied" if oauth_error == "access_denied" else "oauth_error"
                self._send_redirect(
                    f"/?error={err_key}",
                    is_https=config["is_https"],
                    extra_headers=[clear_oauth],
                )
                return

            code = query_params.get("code", [""])[0]
            state = query_params.get("state", [""])[0]
            cookies = parse_cookies(self.headers)
            state_cookie_val = cookies.get(oauth_cookie_name(config["is_https"]), "")

            try:
                user_info = complete_oidc_login(
                    code=code,
                    state=state,
                    state_cookie_value=state_cookie_val,
                    config=config,
                )
            except AuthForbiddenError as forb_err:
                self._send_html(
                    403,
                    render_login_page(
                        nonce,
                        provider_name=config["provider_name"],
                        error_message=str(forb_err),
                    ),
                    is_https=config["is_https"],
                    csp_nonce=nonce,
                    extra_headers=[clear_oauth],
                )
                return
            except ValueError:
                self._send_redirect(
                    "/?error=oauth_state",
                    is_https=config["is_https"],
                    extra_headers=[clear_oauth],
                )
                return
            except Exception:
                self._send_redirect(
                    "/?error=oauth_error",
                    is_https=config["is_https"],
                    extra_headers=[clear_oauth],
                )
                return

            session_token, _ = create_session_token(
                email=user_info["email"],
                name=user_info["name"],
                picture=user_info["picture"],
                secret=config["session_secret"],
                ttl=config["session_ttl"],
            )
            set_session = (
                "Set-Cookie",
                build_set_cookie(
                    session_cookie_name(config["is_https"]),
                    session_token,
                    max_age=config["session_ttl"],
                    is_https=config["is_https"],
                ),
            )
            self._send_redirect(
                "/",
                is_https=config["is_https"],
                extra_headers=[clear_oauth, set_session],
            )
            return

        if route == "/api/web/overview":
            config, _ = self._require_api_auth(require_csrf=False)
            if config is None:
                return
            try:
                payload = asyncio.run(get_dashboard_overview())
                self._send_json(200, payload, is_https=config["is_https"])
            except Exception as exc:
                self._send_json(
                    500,
                    {"status": "error", "message": str(exc)},
                    is_https=config["is_https"],
                )
            return

        self._send_json(
            404,
            {"status": "not_found", "message": "Route introuvable."},
            is_https=ctx["is_https"],
        )

    def do_POST(self) -> None:
        route, query_params = self._resolve_route()
        ctx = get_login_ui_context(self.headers)

        if route == "/api/sync":
            self._handle_cron_sync(query_params, is_https=ctx["is_https"])
            return

        config, _ = self._require_api_auth(require_csrf=True)
        if config is None:
            return

        is_https = config["is_https"]

        if route == "/auth/logout":
            clear_session = (
                "Set-Cookie",
                build_clear_cookie(session_cookie_name(is_https), is_https),
            )
            self._send_json(
                200,
                {"status": "ok"},
                is_https=is_https,
                extra_headers=[clear_session],
            )
            return

        try:
            body = self._read_json_body()
        except _PayloadTooLargeError as too_big:
            self._send_json(413, {"status": "error", "message": str(too_big)}, is_https=is_https)
            return
        except ValueError as bad_req:
            self._send_json(400, {"status": "error", "message": str(bad_req)}, is_https=is_https)
            return

        try:
            if route == "/api/web/sync":
                dry_run = bool(body.get("dry_run", False))
                payload = asyncio.run(sync_keep_to_groceries(dry_run=dry_run))
                self._send_json(200, payload, is_https=is_https)
                return

            if route == "/api/web/test-match":
                text = str(body.get("text", ""))
                payload = asyncio.run(test_match_phrase(text))
                self._send_json(200, payload, is_https=is_https)
                return

            if route == "/api/web/quick-add":
                text = str(body.get("text", ""))
                payload = asyncio.run(quick_add_item(text))
                self._send_json(200, payload, is_https=is_https)
                return

            if route == "/api/web/cleanup":
                raw_keep = body.get("keep", DEFAULT_KEEP_CROSSED_OFF)
                if isinstance(raw_keep, bool):
                    raise ValueError("Paramètre 'keep' invalide.")
                try:
                    keep_count = int(raw_keep)
                except (TypeError, ValueError) as err:
                    raise ValueError("Paramètre 'keep' invalide (entier attendu).") from err
                dry_run = bool(body.get("dry_run", True))
                payload = asyncio.run(
                    cleanup_ourgroceries_crossed_off(keep_count=keep_count, dry_run=dry_run)
                )
                self._send_json(200, payload, is_https=is_https)
                return

            self._send_json(
                404,
                {"status": "not_found", "message": "Route introuvable."},
                is_https=is_https,
            )
        except ValueError as cfg_err:
            self._send_json(
                400,
                {"status": "error", "message": str(cfg_err)},
                is_https=is_https,
            )
        except Exception as exc:
            self._send_json(
                500,
                {"status": "error", "message": str(exc)},
                is_https=is_https,
            )
