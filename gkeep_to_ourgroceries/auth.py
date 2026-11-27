"""Authentification fédérée OIDC (PKCE + JWKS + liste blanche) et sécurité HTTP/CSRF."""

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from typing import Any
import urllib.error
from urllib.parse import urlencode, urlparse
import urllib.request

from gkeep_to_ourgroceries.config import get_env_clean

try:
    import jwt
except ImportError:  # Permet d'exécuter les tests unitaires hors ligne sans PyJWT
    jwt = None

DEFAULT_OAUTH_ISSUER_URL = "https://accounts.google.com"
DEFAULT_OAUTH_PROVIDER_NAME = "Google"
DEFAULT_SESSION_TTL_SECONDS = 43200  # 12 heures
MIN_SESSION_TTL_SECONDS = 300
MAX_SESSION_TTL_SECONDS = 604800  # 7 jours
OAUTH_STATE_TTL_SECONDS = 300  # 5 minutes
MIN_SESSION_SECRET_LENGTH = 32
ALLOWED_JWT_ALGS = ("RS256", "RS384", "RS512", "ES256", "ES384", "ES512")

_DISCOVERY_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_DISCOVERY_CACHE_TTL = 3600.0
_JWKS_CLIENTS: dict[str, tuple[float, Any]] = {}

_LOCALHOST_NETLOC_RE = re.compile(r"^(?:localhost|127\.0\.0\.1)(?::\d+)?$", re.IGNORECASE)


class AuthConfigError(ValueError):
    """Erreur levée lorsque la configuration OIDC/session est manquante ou invalide."""


class AuthForbiddenError(PermissionError):
    """Erreur levée lorsque l'utilisateur n'est pas autorisé (liste blanche, email non vérifié)."""


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(raw: str) -> bytes:
    padding = "=" * (-len(raw) % 4)
    return base64.urlsafe_b64decode((raw + padding).encode("ascii"))


def _is_safe_endpoint_url(url: str) -> bool:
    """Autorise HTTPS partout, ou HTTP uniquement sur localhost/127.0.0.1."""
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    if parsed.scheme == "https" and bool(parsed.netloc):
        return True
    if parsed.scheme == "http" and _LOCALHOST_NETLOC_RE.match(parsed.netloc or ""):
        return True
    return False


def parse_allowed_emails(raw_value: str) -> set[str]:
    """Découpe OAUTH_ALLOWED_EMAILS (virgules, points-virgules, retours ligne) en set normalisé."""
    if not raw_value:
        return set()
    emails: set[str] = set()
    for part in re.split(r"[,;\r\n]+", raw_value):
        cleaned = part.strip().strip('"').strip("'").strip().lower()
        if cleaned and "@" in cleaned:
            emails.add(cleaned)
    return emails


def is_email_allowed(email: str, allowed_emails: set[str]) -> bool:
    """
    Vérifie si l'adresse e-mail figure dans la liste blanche.
    Comportement fail-closed : si la liste blanche est vide, tout accès est refusé.
    """
    if not allowed_emails or not email:
        return False
    normalized = email.strip().lower()
    return any(hmac.compare_digest(normalized, allowed) for allowed in allowed_emails)


def get_session_secret() -> bytes:
    """Lit et valide SESSION_SECRET (au moins 32 caractères requis, fail-closed)."""
    raw_secret = get_env_clean("SESSION_SECRET")
    if len(raw_secret) < MIN_SESSION_SECRET_LENGTH:
        raise AuthConfigError(
            "SESSION_SECRET manquant ou trop court : définissez un secret aléatoire "
            f"d'au moins {MIN_SESSION_SECRET_LENGTH} caractères."
        )
    return raw_secret.encode("utf-8")


def _resolve_base_url(headers: Any = None) -> str:
    """Détermine l'URL de base de l'application (APP_BASE_URL > VERCEL_URL > Host)."""
    explicit = get_env_clean("APP_BASE_URL").rstrip("/")
    if explicit:
        if not _is_safe_endpoint_url(explicit):
            raise AuthConfigError(
                "APP_BASE_URL invalide : utilisez https://... (ou http://localhost... en local)."
            )
        return explicit

    vercel_url = get_env_clean("VERCEL_URL").strip()
    if vercel_url:
        if vercel_url.startswith(("https://", "http://")):
            return vercel_url.rstrip("/")
        return f"https://{vercel_url.rstrip('/')}"

    if headers is not None:
        host = (headers.get("Host") or "").strip()
        if host:
            proto = (headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
            if proto not in ("http", "https"):
                proto = "http" if _LOCALHOST_NETLOC_RE.match(host) else "https"
            candidate = f"{proto}://{host}"
            if _is_safe_endpoint_url(candidate):
                return candidate

    raise AuthConfigError(
        "Impossible de déterminer l'URL de base : renseignez APP_BASE_URL."
    )


def get_login_ui_context(headers: Any = None) -> dict[str, Any]:
    """Retourne les informations minimales d'affichage pour la page de login (même si la config est incomplète)."""
    provider_name = get_env_clean("OAUTH_PROVIDER_NAME", DEFAULT_OAUTH_PROVIDER_NAME) or DEFAULT_OAUTH_PROVIDER_NAME
    is_https = False
    try:
        base_url = _resolve_base_url(headers)
        is_https = base_url.startswith("https://")
    except AuthConfigError:
        proto = (headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower() if headers else ""
        is_https = proto == "https"
    return {
        "provider_name": provider_name,
        "is_https": is_https,
    }


def get_auth_config(headers: Any = None) -> dict[str, Any]:
    """Charge et valide la configuration OIDC, liste blanche et session."""
    issuer_url = (get_env_clean("OAUTH_ISSUER_URL", DEFAULT_OAUTH_ISSUER_URL) or DEFAULT_OAUTH_ISSUER_URL).rstrip("/")
    if not _is_safe_endpoint_url(issuer_url):
        raise AuthConfigError(
            "OAUTH_ISSUER_URL invalide : doit commencer par https:// (ou http://localhost en local)."
        )

    provider_name = get_env_clean("OAUTH_PROVIDER_NAME", DEFAULT_OAUTH_PROVIDER_NAME) or DEFAULT_OAUTH_PROVIDER_NAME
    client_id = get_env_clean("OAUTH_CLIENT_ID")
    client_secret = get_env_clean("OAUTH_CLIENT_SECRET")
    allowed_emails = parse_allowed_emails(get_env_clean("OAUTH_ALLOWED_EMAILS"))

    missing: list[str] = []
    if not client_id:
        missing.append("OAUTH_CLIENT_ID")
    if not client_secret:
        missing.append("OAUTH_CLIENT_SECRET")
    if not allowed_emails:
        missing.append("OAUTH_ALLOWED_EMAILS")
    if missing:
        raise AuthConfigError(
            f"Configuration OAuth2 incomplète : {', '.join(missing)} requis."
        )

    session_secret = get_session_secret()

    raw_ttl = get_env_clean("SESSION_TTL_SECONDS")
    ttl = DEFAULT_SESSION_TTL_SECONDS
    if raw_ttl:
        try:
            ttl = int(raw_ttl)
        except ValueError as err:
            raise AuthConfigError(
                f"SESSION_TTL_SECONDS invalide ('{raw_ttl}') : entier attendu."
            ) from err
        ttl = max(MIN_SESSION_TTL_SECONDS, min(MAX_SESSION_TTL_SECONDS, ttl))

    base_url = _resolve_base_url(headers)
    is_https = base_url.startswith("https://")

    return {
        "issuer_url": issuer_url,
        "provider_name": provider_name,
        "client_id": client_id,
        "client_secret": client_secret,
        "allowed_emails": allowed_emails,
        "session_secret": session_secret,
        "session_ttl": ttl,
        "base_url": base_url,
        "redirect_uri": f"{base_url}/auth/callback",
        "is_https": is_https,
    }


def _derive_key(secret: bytes, purpose: str) -> bytes:
    return hmac.new(secret, f"gkeep-auth:{purpose}".encode("utf-8"), hashlib.sha256).digest()


def sign_token(payload: dict[str, Any], secret: bytes, purpose: str) -> str:
    """Signe un dictionnaire JSON en token stateless HMAC-SHA256 avec séparation de domaine."""
    raw_json = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload_b64 = _b64url_encode(raw_json)
    signing_input = f"v1.{payload_b64}".encode("ascii")
    sig = hmac.new(_derive_key(secret, purpose), signing_input, hashlib.sha256).digest()
    return f"v1.{payload_b64}.{_b64url_encode(sig)}"


def verify_token(
    token: str,
    secret: bytes,
    purpose: str,
    now: float | None = None,
) -> dict[str, Any] | None:
    """Vérifie la signature, la version et les horodatages (`exp`, `iat`) d'un token."""
    if not token or not isinstance(token, str):
        return None
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != "v1":
        return None

    payload_b64, sig_b64 = parts[1], parts[2]
    signing_input = f"v1.{payload_b64}".encode("ascii")
    expected_sig = hmac.new(_derive_key(secret, purpose), signing_input, hashlib.sha256).digest()

    try:
        provided_sig = _b64url_decode(sig_b64)
    except Exception:
        return None

    if not hmac.compare_digest(provided_sig, expected_sig):
        return None

    try:
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception:
        return None

    if not isinstance(payload, dict):
        return None

    current_time = time.time() if now is None else now
    exp = payload.get("exp")
    iat = payload.get("iat")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)) or exp <= current_time:
        return None
    if isinstance(iat, bool) or not isinstance(iat, (int, float)) or iat > current_time + 60:
        return None

    return payload


def session_cookie_name(is_https: bool) -> str:
    return "__Host-gkeep_session" if is_https else "gkeep_session"


def oauth_cookie_name(is_https: bool) -> str:
    return "__Host-gkeep_oauth" if is_https else "gkeep_oauth"


def parse_cookies(headers: Any) -> dict[str, str]:
    """Extrait les cookies depuis le header `Cookie` de manière tolérante."""
    if headers is None:
        return {}
    raw_cookie = headers.get("Cookie", "") if hasattr(headers, "get") else ""
    if not raw_cookie:
        return {}
    cookies: dict[str, str] = {}
    for segment in raw_cookie.split(";"):
        if "=" not in segment:
            continue
        name, value = segment.split("=", 1)
        clean_name = name.strip()
        if clean_name:
            cookies[clean_name] = value.strip()
    return cookies


def build_set_cookie(name: str, value: str, max_age: int, is_https: bool) -> str:
    """Construit un header Set-Cookie durci (HttpOnly, SameSite=Lax, Secure en HTTPS)."""
    parts = [
        f"{name}={value}",
        "Path=/",
        f"Max-Age={max(0, int(max_age))}",
        "HttpOnly",
        "SameSite=Lax",
    ]
    if is_https:
        parts.append("Secure")
    return "; ".join(parts)


def build_clear_cookie(name: str, is_https: bool) -> str:
    """Construit un header Set-Cookie pour supprimer immédiatement un cookie."""
    parts = [
        f"{name}=",
        "Path=/",
        "Max-Age=0",
        "Expires=Thu, 01 Jan 1970 00:00:00 GMT",
        "HttpOnly",
        "SameSite=Lax",
    ]
    if is_https:
        parts.append("Secure")
    return "; ".join(parts)


def create_session_token(
    email: str,
    name: str,
    picture: str,
    secret: bytes,
    ttl: int = DEFAULT_SESSION_TTL_SECONDS,
    now: float | None = None,
) -> tuple[str, dict[str, Any]]:
    """Crée un jeton de session signé incluant un jeton CSRF dédié."""
    issued_at = int(time.time() if now is None else now)
    payload: dict[str, Any] = {
        "email": email.strip().lower(),
        "name": (name or "").strip(),
        "picture": (picture or "").strip(),
        "csrf": secrets.token_urlsafe(32),
        "iat": issued_at,
        "exp": issued_at + int(ttl),
    }
    return sign_token(payload, secret, purpose="session"), payload


def get_authenticated_session(
    headers: Any,
    secret: bytes,
    allowed_emails: set[str],
    is_https: bool,
    now: float | None = None,
) -> dict[str, Any] | None:
    """
    Lit la session depuis les cookies et re-vérifie systématiquement la liste blanche
    (révocation immédiate si un e-mail est retiré de OAUTH_ALLOWED_EMAILS).
    """
    cookies = parse_cookies(headers)
    raw_token = cookies.get(session_cookie_name(is_https), "")
    if not raw_token:
        return None
    session = verify_token(raw_token, secret, purpose="session", now=now)
    if not session:
        return None
    email = str(session.get("email", "")).strip().lower()
    if not is_email_allowed(email, allowed_emails):
        return None
    if not session.get("csrf"):
        return None
    return session


def verify_csrf_request(headers: Any, session: dict[str, Any], expected_origin: str) -> bool:
    """
    Protection CSRF double défense sur les routes mutantes :
    1. En-tête `X-CSRF-Token` == `session['csrf']`
    2. Vérification de `Origin` (si présent) et `Sec-Fetch-Site` (si présent)
    """
    if headers is None or not session:
        return False

    provided_csrf = (headers.get("X-CSRF-Token") or "").strip()
    expected_csrf = str(session.get("csrf", ""))
    if not provided_csrf or not expected_csrf:
        return False
    if not hmac.compare_digest(provided_csrf, expected_csrf):
        return False

    origin = (headers.get("Origin") or "").strip().rstrip("/")
    if origin and not hmac.compare_digest(origin, expected_origin.rstrip("/")):
        return False

    sec_fetch_site = (headers.get("Sec-Fetch-Site") or "").strip().lower()
    if sec_fetch_site and sec_fetch_site not in ("same-origin", "none"):
        return False

    return True


def discover_oidc_provider(issuer_url: str, force_refresh: bool = False) -> dict[str, Any]:
    """Récupère et met en cache les métadonnées `.well-known/openid-configuration` de l'IdP."""
    normalized_issuer = issuer_url.rstrip("/")
    now = time.time()
    cached = _DISCOVERY_CACHE.get(normalized_issuer)
    if not force_refresh and cached is not None and (now - cached[0]) < _DISCOVERY_CACHE_TTL:
        return cached[1]

    discovery_url = f"{normalized_issuer}/.well-known/openid-configuration"
    req = urllib.request.Request(
        discovery_url,
        headers={"Accept": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            doc = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        raise RuntimeError(
            f"Impossible de récupérer la configuration OIDC ({discovery_url}) : {exc}"
        ) from exc

    if not isinstance(doc, dict):
        raise RuntimeError("Document OIDC discovery invalide.")

    for required_key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        endpoint = str(doc.get(required_key, "")).strip()
        if not endpoint or not _is_safe_endpoint_url(endpoint):
            raise RuntimeError(
                f"Endpoint OIDC '{required_key}' manquant ou non sécurisé : '{endpoint}'."
            )

    _DISCOVERY_CACHE[normalized_issuer] = (now, doc)
    return doc


def generate_pkce_pair() -> tuple[str, str]:
    """Génère une paire PKCE (code_verifier, code_challenge S256)."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = _b64url_encode(digest)
    return verifier, challenge


def build_authorization_redirect(
    config: dict[str, Any],
    discovery: dict[str, Any],
    now: float | None = None,
) -> tuple[str, str]:
    """
    Construit l'URL de redirection vers l'IdP OIDC avec state, nonce et PKCE (S256),
    ainsi que la valeur du cookie temporaire signé `oauth_state`.
    """
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier, challenge = generate_pkce_pair()
    issued_at = int(time.time() if now is None else now)

    state_payload = {
        "state": state,
        "nonce": nonce,
        "verifier": verifier,
        "iat": issued_at,
        "exp": issued_at + OAUTH_STATE_TTL_SECONDS,
    }
    state_cookie_value = sign_token(state_payload, config["session_secret"], purpose="oauth-state")

    params: dict[str, str] = {
        "response_type": "code",
        "client_id": config["client_id"],
        "redirect_uri": config["redirect_uri"],
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if config["issuer_url"].startswith("https://accounts.google.com"):
        params["prompt"] = "select_account"

    auth_endpoint = str(discovery["authorization_endpoint"])
    separator = "&" if "?" in auth_endpoint else "?"
    redirect_url = f"{auth_endpoint}{separator}{urlencode(params)}"
    return redirect_url, state_cookie_value


def exchange_code_for_tokens(
    token_endpoint: str,
    code: str,
    verifier: str,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
) -> dict[str, Any]:
    """Échange le code OAuth2 contre `id_token` et `access_token` auprès du token_endpoint."""
    body = urlencode(
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "client_secret": client_secret,
            "code_verifier": verifier,
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        token_endpoint,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as http_err:
        err_body = http_err.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"Échec d'échange du code OAuth2 (HTTP {http_err.code}) : {err_body[:200]}"
        ) from http_err
    except Exception as exc:
        raise RuntimeError(f"Erreur réseau lors de l'échange OAuth2 : {exc}") from exc

    if not isinstance(payload, dict) or not payload.get("id_token"):
        raise RuntimeError("Réponse token OIDC invalide : 'id_token' absent.")
    return payload


def _get_jwk_client(jwks_uri: str) -> Any:
    if jwt is None:
        raise RuntimeError(
            "Le module Python 'PyJWT[crypto]' est requis pour vérifier les jetons OIDC."
        )
    now = time.time()
    cached = _JWKS_CLIENTS.get(jwks_uri)
    if cached is not None and (now - cached[0]) < _DISCOVERY_CACHE_TTL:
        return cached[1]
    client = jwt.PyJWKClient(jwks_uri, cache_keys=True, lifespan=3600)
    _JWKS_CLIENTS[jwks_uri] = (now, client)
    return client


def verify_id_token(
    id_token: str,
    jwks_uri: str,
    expected_issuer: str,
    expected_audience: str,
    expected_nonce: str,
) -> dict[str, Any]:
    """Valide cryptographiquement l'id_token OIDC via JWKS (algorithmes asymétriques uniquement)."""
    if jwt is None:
        raise RuntimeError(
            "Le module Python 'PyJWT[crypto]' est requis pour vérifier les jetons OIDC."
        )

    jwk_client = _get_jwk_client(jwks_uri)
    signing_key = jwk_client.get_signing_key_from_jwt(id_token)
    claims = jwt.decode(
        id_token,
        signing_key.key,
        algorithms=list(ALLOWED_JWT_ALGS),
        audience=expected_audience,
        issuer=expected_issuer,
        options={"require": ["exp", "iat", "iss", "aud", "sub"]},
    )

    token_nonce = str(claims.get("nonce", ""))
    if not expected_nonce or not hmac.compare_digest(token_nonce, expected_nonce):
        raise ValueError("Nonce OIDC invalide ou manquant dans id_token.")

    return claims


def fetch_userinfo(userinfo_endpoint: str, access_token: str) -> dict[str, Any]:
    """Interroge userinfo_endpoint si l'id_token ne contient pas l'e-mail."""
    req = urllib.request.Request(
        userinfo_endpoint,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not isinstance(data, dict):
        raise RuntimeError("Réponse userinfo OIDC invalide.")
    return data


def complete_oidc_login(
    code: str,
    state: str,
    state_cookie_value: str,
    config: dict[str, Any],
    discovery: dict[str, Any] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """
    Finalise le callback OIDC :
    - Vérifie state/nonce/PKCE via le cookie signé
    - Échange le code contre les tokens
    - Valide la signature JWKS de id_token
    - Exige `email_verified is True` et l'appartenance à `OAUTH_ALLOWED_EMAILS`
    """
    if not code or not state:
        raise ValueError("Paramètres OAuth2 'code' ou 'state' manquants.")

    state_data = verify_token(
        state_cookie_value,
        config["session_secret"],
        purpose="oauth-state",
        now=now,
    )
    if not state_data:
        raise ValueError("Session OAuth2 expirée ou invalide. Veuillez réessayer.")

    cookie_state = str(state_data.get("state", ""))
    if not cookie_state or not hmac.compare_digest(state, cookie_state):
        raise ValueError("Paramètre 'state' OAuth2 invalide.")

    oidc_doc = discovery or discover_oidc_provider(config["issuer_url"])
    expected_issuer = str(oidc_doc.get("issuer") or config["issuer_url"]).rstrip("/")

    tokens = exchange_code_for_tokens(
        token_endpoint=str(oidc_doc["token_endpoint"]),
        code=code,
        verifier=str(state_data["verifier"]),
        client_id=config["client_id"],
        client_secret=config["client_secret"],
        redirect_uri=config["redirect_uri"],
    )

    claims = verify_id_token(
        id_token=str(tokens["id_token"]),
        jwks_uri=str(oidc_doc["jwks_uri"]),
        expected_issuer=expected_issuer,
        expected_audience=config["client_id"],
        expected_nonce=str(state_data["nonce"]),
    )

    email = claims.get("email")
    email_verified = claims.get("email_verified")
    name = claims.get("name") or ""
    picture = claims.get("picture") or ""

    if not email and oidc_doc.get("userinfo_endpoint") and tokens.get("access_token"):
        userinfo_url = str(oidc_doc["userinfo_endpoint"])
        if _is_safe_endpoint_url(userinfo_url):
            userinfo = fetch_userinfo(userinfo_url, str(tokens["access_token"]))
            if userinfo.get("sub") != claims.get("sub"):
                raise ValueError("Incohérence 'sub' entre id_token et userinfo.")
            email = userinfo.get("email")
            email_verified = userinfo.get("email_verified")
            name = name or userinfo.get("name") or ""
            picture = picture or userinfo.get("picture") or ""

    if email_verified is not True:
        raise AuthForbiddenError(
            "Adresse e-mail non vérifiée par le fournisseur d'identité."
        )

    clean_email = str(email or "").strip().lower()
    if not is_email_allowed(clean_email, config["allowed_emails"]):
        raise AuthForbiddenError(
            f"Accès refusé : l'adresse '{clean_email or '?'}' n'est pas autorisée."
        )

    return {
        "email": clean_email,
        "name": str(name).strip(),
        "picture": str(picture).strip(),
    }


def generate_csp_nonce() -> str:
    """Génère un nonce aléatoire par requête pour Content-Security-Policy."""
    return secrets.token_urlsafe(16)


def build_security_headers(
    is_https: bool,
    csp_nonce: str | None = None,
) -> list[tuple[str, str]]:
    """Retourne les en-têtes de sécurité HTTP appliqués à toutes les réponses web."""
    headers = [
        ("X-Frame-Options", "DENY"),
        ("X-Content-Type-Options", "nosniff"),
        ("Referrer-Policy", "no-referrer"),
        ("Permissions-Policy", "camera=(), microphone=(), geolocation=()"),
        ("Cache-Control", "no-store"),
    ]
    if is_https:
        headers.append(
            ("Strict-Transport-Security", "max-age=63072000; includeSubDomains")
        )
    if csp_nonce:
        csp = (
            "default-src 'none'; "
            f"script-src 'nonce-{csp_nonce}'; "
            f"style-src 'nonce-{csp_nonce}'; "
            "img-src 'self' https: data:; "
            "connect-src 'self'; "
            "font-src 'self'; "
            "frame-ancestors 'none'; "
            "base-uri 'none'; "
            "form-action 'self'"
        )
        headers.append(("Content-Security-Policy", csp))
    return headers
