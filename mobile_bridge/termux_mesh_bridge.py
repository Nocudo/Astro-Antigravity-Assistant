#!/usr/bin/env python3
"""Authenticated Tailscale Mesh Bridge for Termux `agy` CLI instances (s24 / a54).

Exposes the exact same HTTP JSON contract as Windows `backend/mesh_api.py`:
- GET  /api/status : returns tracked agy runs and spoken status summary
- POST /api/prompt : starts `agy -p <prompt>` asynchronously and notifies on completion
"""

from __future__ import annotations

import argparse
import hmac
import ipaddress
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_PATH = Path("~/.config/astro_bridge/config.json").expanduser()
DEFAULT_JOBS_PATH = Path("~/.config/astro_bridge/jobs.json").expanduser()

ALLOWED_NETWORKS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),  # Tailscale CGNAT
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
)


def is_ip_allowed(client_ip: str) -> bool:
    """Allow localhost, Tailscale CGNAT, and private RFC1918 LAN addresses."""
    try:
        ip_obj = ipaddress.ip_address(client_ip.split("%", 1)[0])
        if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
            ip_obj = ip_obj.ipv4_mapped
        return any(ip_obj in net for net in ALLOWED_NETWORKS)
    except ValueError:
        return False


def load_token(config_path: Path) -> str:
    """Load `mesh_api_token` from JSON config (BOM-safe)."""
    if not config_path.exists():
        return ""
    try:
        data = json.loads(config_path.read_text(encoding="utf-8-sig"))
        return str(data.get("mesh_api_token", "")).strip()
    except Exception:
        return ""


def send_termux_notification(title: str, content: str) -> None:
    """Emit a Termux notification if termux-notification is installed."""
    exe = shutil.which("termux-notification")
    if not exe:
        return
    try:
        subprocess.run(
            [exe, "--id", "astro-agy", "--title", title, "--content", content[:180]],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except Exception:
        pass


class BridgeState:
    """Thread-safe tracker for Termux `agy` background jobs."""

    def __init__(self, node_name: str, token: str, jobs_path: Path, agy_bin: str = "agy") -> None:
        self.node_name = node_name
        self.token = token
        self.jobs_path = jobs_path
        self.agy_bin = agy_bin
        self._lock = threading.Lock()
        self._jobs: list[dict[str, Any]] = self._load_jobs()

    def _load_jobs(self) -> list[dict[str, Any]]:
        if not self.jobs_path.exists():
            return []
        try:
            raw = json.loads(self.jobs_path.read_text(encoding="utf-8-sig"))
            if isinstance(raw, list):
                return raw[:20]
        except Exception:
            pass
        return []

    def _save_jobs_locked(self) -> None:
        try:
            self.jobs_path.parent.mkdir(parents=True, exist_ok=True)
            self.jobs_path.write_text(
                json.dumps(self._jobs[:20], ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    def verify_token(self, header_value: str | None) -> bool:
        if not self.token or not header_value:
            return False
        return hmac.compare_digest(header_value.strip(), self.token)

    def get_status_payload(self) -> dict[str, Any]:
        with self._lock:
            jobs_copy = [dict(j) for j in self._jobs[:20]]
        running = sum(1 for j in jobs_copy if j.get("status") == "running")
        errors = sum(1 for j in jobs_copy if j.get("status") == "error")
        if running > 0:
            spoken = f"{running} tarea activa en {self.node_name}"
        elif jobs_copy:
            spoken = f"Listo en {self.node_name}"
        else:
            spoken = f"{self.node_name} en linea"
        return {
            "ok": True,
            "host": self.node_name,
            "summary": {
                "running_count": running,
                "attention_count": errors,
                "conversations_count": len(jobs_copy),
            },
            "spoken_status": spoken,
            "conversations": jobs_copy,
        }

    def start_prompt(self, prompt: str, new_conversation: bool = True) -> str:
        job_id = uuid.uuid4().hex[:10]
        job = {
            "id": job_id,
            "prompt": prompt[:240],
            "status": "running",
            "new_conversation": bool(new_conversation),
            "started_at": int(time.time()),
            "finished_at": None,
            "output_preview": "",
        }
        with self._lock:
            self._jobs.insert(0, job)
            self._jobs = self._jobs[:20]
            self._save_jobs_locked()

        worker = threading.Thread(
            target=self._run_agy_job,
            args=(job_id, prompt, new_conversation),
            daemon=True,
        )
        worker.start()
        return job_id

    def _run_agy_job(self, job_id: str, prompt: str, new_conversation: bool) -> None:
        cmd = [
            self.agy_bin,
            "-p",
            prompt,
            "--mode",
            "auto",
            "--dangerously-skip-permissions",
            "--output-format",
            "text",
        ]
        if not new_conversation:
            cmd.append("-c")

        status = "done"
        preview = ""
        try:
            proc = subprocess.run(
                cmd,
                cwd=os.path.expanduser("~"),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=600,
                check=False,
            )
            combined = (proc.stdout or "").strip() or (proc.stderr or "").strip()
            preview = " ".join(combined.split())[:220]
            if proc.returncode != 0:
                status = "error"
                if not preview:
                    preview = f"Exit code {proc.returncode}"
        except subprocess.TimeoutExpired:
            status = "error"
            preview = "Timeout tras 600s"
        except Exception as exc:
            status = "error"
            preview = str(exc)[:220]

        with self._lock:
            for item in self._jobs:
                if item.get("id") == job_id:
                    item["status"] = status
                    item["finished_at"] = int(time.time())
                    item["output_preview"] = preview
                    break
            self._save_jobs_locked()

        notif_body = preview or ("Listo" if status == "done" else "Error en agy")
        send_termux_notification(f"Astro ({self.node_name})", notif_body)


def make_handler(state: BridgeState) -> type[BaseHTTPRequestHandler]:
    """Bind request handler class to shared BridgeState."""

    class AstroBridgeHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)

        def _authorize(self) -> bool:
            client_ip = self.client_address[0] if self.client_address else ""
            if not is_ip_allowed(client_ip):
                self._send_json(403, {"ok": False, "error": "IP not allowed"})
                return False
            token_hdr = self.headers.get("X-Astro-Token")
            if not state.verify_token(token_hdr):
                self._send_json(401, {"ok": False, "error": "Unauthorized"})
                return False
            return True

        def do_GET(self) -> None:  # noqa: N802
            if not self._authorize():
                return
            if self.path.rstrip("/") == "/api/status":
                self._send_json(200, state.get_status_payload())
                return
            self._send_json(404, {"ok": False, "error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._authorize():
                return
            if self.path.rstrip("/") != "/api/prompt":
                self._send_json(404, {"ok": False, "error": "Not found"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json(400, {"ok": False, "error": "Invalid Content-Length"})
                return
            if length <= 0 or length > 262144:
                self._send_json(400, {"ok": False, "error": "Invalid body length"})
                return
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8"))
            except Exception:
                self._send_json(400, {"ok": False, "error": "Invalid JSON"})
                return

            prompt = str(body.get("prompt", "")).strip()
            if not prompt:
                self._send_json(400, {"ok": False, "error": "Empty prompt"})
                return

            new_conv = bool(body.get("new_conversation", True))
            job_id = state.start_prompt(prompt, new_conversation=new_conv)
            self._send_json(
                200,
                {
                    "ok": True,
                    "host": state.node_name,
                    "job_id": job_id,
                    "message": f"Ejecutando en agy ({state.node_name})",
                },
            )

    return AstroBridgeHandler


def run_self_test() -> int:
    """Run ephemeral HTTP auth and status verification without invoking `agy`."""
    test_token = "self-test-token-123456"
    with tempfile.TemporaryDirectory() as tmp:
        jobs_path = Path(tmp) / "jobs.json"
        state = BridgeState(node_name="test-mobile", token=test_token, jobs_path=jobs_path)
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{port}/api/status"
            # 1. Missing token -> HTTP 401
            try:
                urllib.request.urlopen(url, timeout=3)
                raise AssertionError("Expected 401 without token")
            except urllib.error.HTTPError as exc:
                assert exc.code == 401, f"Expected 401, got {exc.code}"

            # 2. Valid token -> HTTP 200
            req = urllib.request.Request(url, headers={"X-Astro-Token": test_token})
            with urllib.request.urlopen(req, timeout=3) as resp:
                assert resp.status == 200, f"Expected 200, got {resp.status}"
                payload = json.loads(resp.read().decode("utf-8"))
                assert payload.get("ok") is True
                assert payload.get("host") == "test-mobile"
            print("SELF_TEST_OK")
            return 0
        finally:
            server.shutdown()
            server.server_close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Astro Termux agy Mesh Bridge")
    parser.add_argument("--node-name", default="mobile", help="Mesh host label (s24 or a54)")
    parser.add_argument("--port", type=int, default=5765, help="TCP port to bind (default 5765)")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH, help="JSON config path")
    parser.add_argument("--jobs", type=Path, default=DEFAULT_JOBS_PATH, help="Jobs persistence path")
    parser.add_argument("--agy-bin", default="agy", help="Path or binary name for agy CLI")
    parser.add_argument("--self-test", action="store_true", help="Run loopback auth self-test and exit")
    args = parser.parse_args()

    if args.self_test:
        return run_self_test()

    token = load_token(args.config)
    if not token:
        raise SystemExit(f"Missing mesh_api_token in {args.config}")

    state = BridgeState(
        node_name=args.node_name,
        token=token,
        jobs_path=args.jobs,
        agy_bin=args.agy_bin,
    )
    server = ThreadingHTTPServer(("0.0.0.0", args.port), make_handler(state))
    print(f"Astro Termux bridge [{args.node_name}] listening on 0.0.0.0:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
