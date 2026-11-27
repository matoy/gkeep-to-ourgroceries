"""Point d'entrée HTTP pour Vercel Serverless Functions (/api/sync)."""

import asyncio
from http.server import BaseHTTPRequestHandler
import json
from urllib.parse import parse_qs, urlparse

from gkeep_to_ourgroceries.sync_service import is_authorized, sync_keep_to_groceries


class handler(BaseHTTPRequestHandler):
    """Gestionnaire HTTP Vercel pour /api/sync."""

    def _handle_request(self):
        parsed_url = urlparse(self.path)
        query_params = parse_qs(parsed_url.query)

        if not is_authorized(self.headers):
            self._send_json(
                401,
                {
                    "status": "error",
                    "message": "Non autorisé : CRON_SECRET invalide ou manquant.",
                },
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
                    )
                    return

        try:
            payload = asyncio.run(
                sync_keep_to_groceries(
                    dry_run=dry_run,
                    keep_crossed_off=keep_crossed_off,
                )
            )
            self._send_json(200, payload)
        except ValueError as cfg_err:
            self._send_json(
                400,
                {
                    "status": "config_error",
                    "message": str(cfg_err),
                },
            )
        except Exception as exc:
            self._send_json(
                500,
                {
                    "status": "error",
                    "message": f"Erreur lors de la synchronisation : {str(exc)}",
                },
            )

    def do_GET(self):
        self._handle_request()

    def do_POST(self):
        self._handle_request()

    def _send_json(self, status_code: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)
