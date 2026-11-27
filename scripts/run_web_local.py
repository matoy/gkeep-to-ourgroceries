#!/usr/bin/env python3
"""
Serveur HTTP local pour tester l'interface web, l'authentification OIDC et /api/sync.

Utilisation :
    python scripts/run_web_local.py
    python scripts/run_web_local.py --port 8000
"""

import argparse
from http.server import ThreadingHTTPServer
import os
from pathlib import Path
import sys
from urllib.parse import urlparse

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from api.sync import handler as sync_handler
from api.web import handler as web_handler
from gkeep_to_ourgroceries.config import load_env_file


def load_local_env() -> None:
    """Charge .env sans écraser les variables déjà définies dans le shell."""
    cwd_env = Path.cwd() / ".env"
    root_env = PROJECT_ROOT / ".env"
    env_file = cwd_env if cwd_env.exists() else root_env
    if env_file.exists():
        for key, val in load_env_file(env_file).items():
            os.environ.setdefault(key, val)


class LocalRouterHandler(web_handler):
    """Route /api/sync vers api.sync.handler et tout le reste vers api.web.handler."""

    def do_GET(self) -> None:
        if urlparse(self.path).path == "/api/sync":
            sync_handler._handle_request(self)
            return
        super().do_GET()

    def do_POST(self) -> None:
        if urlparse(self.path).path == "/api/sync":
            sync_handler._handle_request(self)
            return
        super().do_POST()


def main() -> int:
    if os.name == "nt":
        for stream_name in ("stdout", "stderr"):
            stream = getattr(sys, stream_name, None)
            if stream and hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(
        description="Démarre l'interface web locale de gkeep-to-ourgroceries."
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Port HTTP local (défaut : 8000).",
    )
    args = parser.parse_args()

    load_local_env()
    base_url = f"http://localhost:{args.port}"
    os.environ.setdefault("APP_BASE_URL", base_url)

    server = ThreadingHTTPServer(("127.0.0.1", args.port), LocalRouterHandler)
    print(f"🚀 Interface web locale disponible sur : {base_url}")
    print(f"🔐 Redirect URI OAuth2 à déclarer     : {base_url}/auth/callback")
    print(f"⏱️  Endpoint CRON disponible sur       : {base_url}/api/sync")
    print("Appuyez sur Ctrl+C pour arrêter le serveur.")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n👋 Serveur arrêté.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
