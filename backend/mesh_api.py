"""Authenticated Tailscale/LAN HTTP JSON bridge exposing Astro status and prompt dispatch to mobile nodes."""

from __future__ import annotations

import hmac
import ipaddress
import json
import logging
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

from backend.antigravity_bridge import send_prompt_to_antigravity
from backend.app_launcher import launch_local_app
from backend.voice_commands import build_spoken_status, parse_voice_command

LOG = logging.getLogger("antigravity_assistant.mesh_api")

_ALLOWED_NETS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("100.64.0.0/10"),   # Tailscale CGNAT
    ipaddress.ip_network("192.168.0.0/16"),  # Private LAN
    ipaddress.ip_network("10.0.0.0/8"),      # Private LAN
)


def is_allowed_client_ip(addr: str) -> bool:
    """Restrict access strictly to localhost, Tailscale CGNAT, or private LAN subnets."""
    raw = (addr or "").strip()
    if raw.startswith("::ffff:"):
        raw = raw[7:]
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return False
    return any(ip in net for net in _ALLOWED_NETS)


def _compact_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    convs = []
    for c in (snapshot.get("conversations") or [])[:12]:
        convs.append(
            {
                "id": c.get("id") or "",
                "title": c.get("title") or "",
                "project_name": c.get("project_name") or "",
                "status_badge": c.get("status_badge") or "",
                "is_running": bool(c.get("is_running")),
                "waiting_for_user": bool(c.get("waiting_for_user")),
            }
        )
    return {
        "ok": True,
        "host": socket.gethostname(),
        "summary": snapshot.get("summary") or {},
        "spoken_status": build_spoken_status(snapshot),
        "conversations": convs,
    }


class MeshApiServer:
    """Lightweight threaded HTTP server bound to 0.0.0.0 for Tailscale mobile clients (s24 / a54)."""

    def __init__(
        self,
        get_snapshot: Callable[[], dict[str, Any]],
        get_token: Callable[[], str],
        port: int = 5765,
        bind_host: str = "0.0.0.0",
    ) -> None:
        self._get_snapshot = get_snapshot
        self._get_token = get_token
        self._port = int(port)
        self._bind_host = bind_host
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        if self._httpd is not None:
            return int(self._httpd.server_address[1])
        return self._port

    def start(self) -> int:
        if self._httpd is not None:
            return self.port

        parent = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt: str, *args: Any) -> None:
                LOG.debug("MeshAPI %s - %s", self.address_string(), fmt % args)

            def _send_json(self, code: int, payload: dict[str, Any]) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _authorize(self) -> bool:
                client_ip = self.client_address[0] if self.client_address else ""
                if not is_allowed_client_ip(client_ip):
                    self._send_json(403, {"ok": False, "error": "Source IP not allowed"})
                    return False
                expected = (parent._get_token() or "").strip()
                provided = (self.headers.get("X-Astro-Token") or "").strip()
                if not expected or not provided or not hmac.compare_digest(expected, provided):
                    self._send_json(401, {"ok": False, "error": "Unauthorized"})
                    return False
                return True

            def _read_json_body(self) -> dict[str, Any]:
                try:
                    length = min(65536, max(0, int(self.headers.get("Content-Length") or 0)))
                except ValueError:
                    return {}
                if length <= 0:
                    return {}
                raw = self.rfile.read(length)
                try:
                    data = json.loads(raw.decode("utf-8"))
                    return data if isinstance(data, dict) else {}
                except Exception:
                    return {}

            def do_GET(self) -> None:
                if not self._authorize():
                    return
                if self.path.split("?")[0] == "/api/status":
                    snap = parent._get_snapshot() or {}
                    self._send_json(200, _compact_snapshot(snap))
                    return
                self._send_json(404, {"ok": False, "error": "Not found"})

            def do_POST(self) -> None:
                if not self._authorize():
                    return
                path = self.path.split("?")[0]
                body = self._read_json_body()

                if path == "/api/open_app":
                    app_query = str(body.get("app_query") or "").strip()
                    search_query = str(body.get("search_query") or "").strip()
                    if not app_query:
                        self._send_json(400, {"ok": False, "error": "Missing app_query"})
                        return
                    res = launch_local_app(app_query, search_query=search_query)
                    res["host"] = socket.gethostname()
                    self._send_json(200 if res.get("ok") else 404, res)
                    return

                if path == "/api/prompt":
                    prompt = str(body.get("prompt") or "").strip()
                    if not prompt:
                        self._send_json(400, {"ok": False, "error": "Missing prompt"})
                        return
                    parsed = parse_voice_command(prompt, wake_word="astro")
                    if parsed.get("action") == "open_app":
                        res = launch_local_app(
                            str(parsed.get("app_query") or ""),
                            search_query=str(parsed.get("search_query") or ""),
                        )
                        res["host"] = socket.gethostname()
                        res["routed"] = "open_app"
                        self._send_json(200 if res.get("ok") else 404, res)
                        return

                    new_convo = bool(body.get("new_conversation", True))
                    auto_send = bool(body.get("auto_send", True))
                    res = send_prompt_to_antigravity(
                        prompt=prompt,
                        new_conversation=new_convo,
                        auto_send=auto_send,
                        background=True,
                    )
                    res["host"] = socket.gethostname()
                    self._send_json(200 if res.get("ok") else 500, res)
                    return

                self._send_json(404, {"ok": False, "error": "Not found"})

        class _ReusableServer(ThreadingHTTPServer):
            allow_reuse_address = True

        try:
            self._httpd = _ReusableServer((self._bind_host, self._port), _Handler)
        except OSError as exc:
            LOG.warning("Failed to bind MeshApiServer on %s:%s: %s", self._bind_host, self._port, exc)
            return 0

        self._thread = threading.Thread(target=self._httpd.serve_forever, name="AstroMeshApi", daemon=True)
        self._thread.start()
        LOG.info("MeshApiServer listening on %s:%d", self._bind_host, self.port)
        return self.port

    def stop(self) -> None:
        httpd = self._httpd
        self._httpd = None
        if httpd is not None:
            try:
                httpd.shutdown()
                httpd.server_close()
            except Exception:
                pass
