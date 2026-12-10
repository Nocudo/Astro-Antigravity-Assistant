"""Direct Connect HTTP+JSON client for the local Antigravity Desktop language server."""

from __future__ import annotations

import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil

LOG = logging.getLogger("antigravity_assistant.api")

DAEMON_DIR = Path.home() / ".gemini" / "antigravity" / "daemon"
STATE_PBTXT_PATH = Path.home() / ".gemini" / "antigravity" / "antigravity_state.pbtxt"
CONFIG_JSON_PATH = Path.home() / ".gemini" / "config" / "config.json"
PROJECTS_DIR = Path.home() / ".gemini" / "config" / "projects"

DEFAULT_PROJECT_ID = "outside-of-project"
DEFAULT_EXECUTION_POLICY = "CASCADE_COMMANDS_AUTO_EXECUTION_EAGER"

_MODEL_PBTXT_RE = re.compile(r"^\s*last_selected_agent_model:\s*([A-Za-z0-9_.-]+)\s*$", re.M)
_GENERIC_WINDOW_TITLES = {"", "antigravity", "new conversation", "nueva conversación", "home"}


@dataclass(frozen=True)
class LiveHubInfo:
    """Connection metadata for a running Antigravity Desktop hub language_server."""

    pid: int
    http_port: int
    https_port: int
    csrf_token: str
    ls_version: str = ""
    source_path: str = ""


def _live_language_server_pids() -> dict[int, int]:
    """Return {pid: ppid} for running language_server.exe processes."""
    found: dict[int, int] = {}
    for proc in psutil.process_iter(["pid", "ppid", "name"]):
        try:
            name = (proc.info.get("name") or "").lower()
            if "language_server" in name:
                found[int(proc.info["pid"])] = int(proc.info.get("ppid") or 0)
        except Exception:
            continue
    return found


def _antigravity_root_pids() -> set[int]:
    pids: set[int] = set()
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            if (proc.info.get("name") or "").lower() == "antigravity.exe":
                pids.add(int(proc.info["pid"]))
        except Exception:
            continue
    return pids


def _select_live_hub_from_files(
    hub_files: list[Path],
    ls_pids: dict[int, int],
    agy_pids: set[int] | None = None,
) -> LiveHubInfo | None:
    """Select the newest valid hub JSON whose PID belongs to a live language_server process."""
    if not ls_pids or not hub_files:
        return None
    agy_set = agy_pids or set()
    ordered = sorted(
        hub_files,
        key=lambda p: p.stat().st_mtime if p.exists() else 0.0,
        reverse=True,
    )
    fallback_hub: LiveHubInfo | None = None
    for fp in ordered:
        try:
            raw = json.loads(fp.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        if not isinstance(raw, dict):
            continue
        try:
            pid = int(raw.get("pid") or 0)
            http_port = int(raw.get("httpPort") or 0)
            https_port = int(raw.get("httpsPort") or 0)
        except (TypeError, ValueError):
            continue
        csrf = str(raw.get("csrfToken") or "").strip()
        if pid not in ls_pids or http_port <= 0 or not csrf:
            continue
        info = LiveHubInfo(
            pid=pid,
            http_port=http_port,
            https_port=https_port,
            csrf_token=csrf,
            ls_version=str(raw.get("lsVersion") or "").strip(),
            source_path=str(fp),
        )
        # Prefer a hub spawned directly by Antigravity.exe when multiple exist.
        if ls_pids[pid] in agy_set or not agy_set:
            return info
        if fallback_hub is None:
            fallback_hub = info
    return fallback_hub


def discover_live_hub(daemon_dir: Path | None = None) -> LiveHubInfo | None:
    """Discover the running Antigravity Desktop hub language_server from daemon JSON files."""
    target_dir = daemon_dir or DAEMON_DIR
    if not target_dir.exists():
        return None
    hub_files = list(target_dir.glob("hub_*.json"))
    if not hub_files:
        return None
    return _select_live_hub_from_files(
        hub_files=hub_files,
        ls_pids=_live_language_server_pids(),
        agy_pids=_antigravity_root_pids(),
    )


def get_app_storage_path() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Antigravity" / "app_storage.json"


def read_app_storage(path: Path | None = None) -> dict[str, Any]:
    fp = path or get_app_storage_path()
    if not fp.exists():
        return {}
    try:
        data = json.loads(fp.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def read_send_message_shortcut(app_storage_path: Path | None = None) -> str:
    """Return 'modEnter' or 'enter' matching Antigravity's configured composer send shortcut."""
    data = read_app_storage(app_storage_path)
    raw = str(data.get("sendMessageShortcut") or "").strip()
    return "modEnter" if raw == "modEnter" else "enter"


def read_last_selected_model(state_path: Path | None = None) -> str:
    """Parse last_selected_agent_model from ~/.gemini/antigravity/antigravity_state.pbtxt."""
    fp = state_path or STATE_PBTXT_PATH
    if not fp.exists():
        return ""
    try:
        text = fp.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    m = _MODEL_PBTXT_RE.search(text)
    return m.group(1).strip() if m else ""


def read_auto_execution_policy(config_path: Path | None = None) -> str:
    """Read Antigravity's configured terminal autoExecutionPolicy from ~/.gemini/config/config.json."""
    fp = config_path or CONFIG_JSON_PATH
    if fp.exists():
        try:
            data = json.loads(fp.read_text(encoding="utf-8-sig"))
            us = data.get("userSettings") if isinstance(data, dict) else None
            if isinstance(us, dict):
                pol = str(us.get("autoExecutionPolicy") or "").strip()
                if pol:
                    return pol
        except Exception:
            pass
    return DEFAULT_EXECUTION_POLICY


def resolve_default_project_id(
    app_storage_path: Path | None = None,
    projects_dir: Path | None = None,
) -> str:
    """Return the active default projectId for new conversations, falling back to outside-of-project."""
    storage = read_app_storage(app_storage_path)
    cand = str(storage.get("new-convo-last-selected-project") or "").strip()
    if not cand or cand == DEFAULT_PROJECT_ID:
        return DEFAULT_PROJECT_ID
    pdir = projects_dir or PROJECTS_DIR
    proj_file = pdir / f"{cand}.json"
    if not proj_file.exists():
        return DEFAULT_PROJECT_ID
    try:
        meta = json.loads(proj_file.read_text(encoding="utf-8-sig"))
        if isinstance(meta, dict) and meta.get("sidecar"):
            return DEFAULT_PROJECT_ID
    except Exception:
        return DEFAULT_PROJECT_ID
    return cand


def _post_connect_rpc(
    hub: LiveHubInfo,
    procedure: str,
    payload: dict[str, Any],
    timeout_sec: float = 5.0,
) -> tuple[int, dict[str, Any], str]:
    """Call a Connect HTTP+JSON procedure on the local Antigravity hub."""
    url = f"http://127.0.0.1:{hub.http_port}/{procedure.lstrip('/')}"
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": hub.csrf_token,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw.strip() else {}
            return int(resp.status), parsed if isinstance(parsed, dict) else {}, ""
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            err_body = str(exc)
        return int(exc.code), {}, err_body
    except Exception as exc:
        return -1, {}, str(exc)


def wait_for_live_hub(
    timeout_sec: float = 12.0,
    daemon_dir: Path | None = None,
) -> LiveHubInfo | None:
    """Wait until a running Antigravity hub language_server answers HTTP RPC calls."""
    deadline = time.time() + max(0.5, float(timeout_sec))
    while time.time() < deadline:
        hub = discover_live_hub(daemon_dir=daemon_dir)
        if hub is not None:
            status, _data, _err = _post_connect_rpc(
                hub,
                "product.v1.ConversationService/ListConversations",
                {"pageSize": 1},
                timeout_sec=1.5,
            )
            if status == 200:
                return hub
        time.sleep(0.25)
    return None


def resolve_effective_model(hub: LiveHubInfo, state_path: Path | None = None) -> str:
    """Resolve the user's currently selected model ID, validated against the live hub when available."""
    preferred = read_last_selected_model(state_path=state_path)
    status, data, _err = _post_connect_rpc(
        hub,
        "exa.language_server_pb.LanguageServerService/GetCascadeModelConfigData",
        {},
        timeout_sec=2.5,
    )
    if status != 200 or not isinstance(data, dict):
        return preferred

    valid_models: set[str] = set()
    for cfg in data.get("clientModelConfigs") or []:
        if not isinstance(cfg, dict):
            continue
        moa = cfg.get("modelOrAlias") or {}
        if isinstance(moa, dict):
            mid = str(moa.get("model") or "").strip()
            if mid:
                valid_models.add(mid)

    if preferred and (not valid_models or preferred in valid_models):
        return preferred

    default_cfg = data.get("defaultOverrideModelConfig") or {}
    if isinstance(default_cfg, dict):
        moa = default_cfg.get("modelOrAlias") or {}
        if isinstance(moa, dict):
            default_mid = str(moa.get("model") or "").strip()
            if default_mid:
                return default_mid
    return preferred


def list_conversations(hub: LiveHubInfo, page_size: int = 50) -> list[dict[str, Any]]:
    status, data, _err = _post_connect_rpc(
        hub,
        "product.v1.ConversationService/ListConversations",
        {"pageSize": page_size, "includeArchived": False},
        timeout_sec=3.0,
    )
    if status != 200:
        return []
    convs = data.get("conversations")
    return convs if isinstance(convs, list) else []


def _normalize_title_probe(raw_title: str) -> tuple[str, bool]:
    """Strip Antigravity window project suffix and ellipsis; return (clean_title, was_truncated)."""
    s = (raw_title or "").strip()
    if not s:
        return "", False
    # Document names look like "<Title> - Outside of P" or "<Title> - <Project>".
    for sep in (" - Outside of ", " - Sin proyecto", " - "):
        idx = s.rfind(sep)
        if idx > 0:
            s = s[:idx].strip()
            break
    truncated = s.endswith("...") or s.endswith("…")
    if s.endswith("..."):
        s = s[:-3].strip()
    elif s.endswith("…"):
        s = s[:-1].strip()
    return s, truncated


def match_conversation_id(
    conversations: list[dict[str, Any]],
    target_id: str = "",
    target_title: str = "",
    window_title: str = "",
    doc_title: str = "",
) -> tuple[str | None, bool]:
    """Resolve a target conversation ID.

    Returns (conversation_id_or_none, window_is_on_home_or_new_screen).
    """
    clean_id = (target_id or "").strip()
    if clean_id:
        return clean_id, False

    items: list[tuple[str, str]] = []
    for conv in conversations:
        if not isinstance(conv, dict):
            continue
        cid = str(conv.get("id") or "").strip()
        ann = conv.get("annotations") or {}
        state = conv.get("state") or {}
        title = str(ann.get("title") or state.get("summary") or "").strip()
        if cid and title:
            items.append((cid, title))

    def _match_query(query: str, allow_prefix: bool) -> str | None:
        q = query.strip().lower()
        if not q:
            return None
        for cid, title in items:
            if title.lower() == q:
                return cid
        if allow_prefix and len(q) >= 8:
            prefix_hits = [cid for cid, title in items if title.lower().startswith(q)]
            if len(prefix_hits) == 1:
                return prefix_hits[0]
        sub_hits = [cid for cid, title in items if q in title.lower() or (len(title) >= 8 and title.lower() in q)]
        if len(sub_hits) == 1:
            return sub_hits[0]
        return None

    if (target_title or "").strip():
        return _match_query(target_title, allow_prefix=True), False

    # No explicit target: resolve the currently displayed conversation from Antigravity's titles.
    for probe in (doc_title, window_title):
        clean_probe, truncated = _normalize_title_probe(probe)
        if not clean_probe:
            continue
        if clean_probe.lower() in _GENERIC_WINDOW_TITLES:
            return None, True
        matched = _match_query(clean_probe, allow_prefix=True)
        if matched:
            return matched, False
        # If the title was truncated ("Astro Antigravity Message...") and matched >1 chats, fall back cleanly.
        if truncated:
            continue
    return None, False


def send_new_conversation_prompt(
    hub: LiveHubInfo,
    prompt: str,
    model: str = "",
    project_id: str = DEFAULT_PROJECT_ID,
) -> dict[str, Any] | None:
    """Create a new Antigravity conversation and submit the initial prompt via ConversationService."""
    payload: dict[str, Any] = {
        "projectId": project_id or DEFAULT_PROJECT_ID,
        "prompt": [{"text": prompt}],
    }
    if model:
        payload["model"] = model

    status, data, err = _post_connect_rpc(
        hub,
        "product.v1.ConversationService/CreateConversation",
        payload,
        timeout_sec=8.0,
    )
    # If an explicit model placeholder is rejected after an app update, retry once with server default.
    if status != 200 and model:
        LOG.warning("CreateConversation rejected model=%r (%s: %s); retrying without model", model, status, err[:180])
        fallback_payload = {"projectId": project_id or DEFAULT_PROJECT_ID, "prompt": [{"text": prompt}]}
        status, data, err = _post_connect_rpc(
            hub,
            "product.v1.ConversationService/CreateConversation",
            fallback_payload,
            timeout_sec=8.0,
        )

    if status != 200:
        LOG.warning("CreateConversation HTTP %s failed: %s", status, err[:240])
        return None

    conv = data.get("conversation") if isinstance(data.get("conversation"), dict) else {}
    cid = str(conv.get("id") or "")
    LOG.info("Antigravity API CreateConversation ok cid=%s model=%s project=%s", cid, model or "default", project_id)
    return {
        "ok": True,
        "sent": True,
        "new_conversation": True,
        "conversation_id": cid,
        "fallback_clipboard": False,
        "background": True,
        "transport": "api",
        "message": "Prompt enviado a Antigravity",
    }


def send_existing_conversation_prompt(
    hub: LiveHubInfo,
    cascade_id: str,
    prompt: str,
    model: str = "",
    auto_execution_policy: str = "",
) -> dict[str, Any] | None:
    """Send a message directly into an existing Antigravity conversation via LanguageServerService."""
    planner_cfg: dict[str, Any] = {}
    if model:
        planner_cfg["planModel"] = model
        planner_cfg["requestedModel"] = {"model": model}
    policy = (auto_execution_policy or read_auto_execution_policy()).strip()
    if policy:
        planner_cfg["toolConfig"] = {
            "runCommand": {
                "autoCommandConfig": {
                    "autoExecutionPolicy": policy,
                }
            }
        }

    payload: dict[str, Any] = {
        "cascadeId": cascade_id,
        "items": [{"text": prompt}],
    }
    if planner_cfg:
        payload["cascadeConfig"] = {"plannerConfig": planner_cfg}

    status, _data, err = _post_connect_rpc(
        hub,
        "exa.language_server_pb.LanguageServerService/SendUserCascadeMessage",
        payload,
        timeout_sec=8.0,
    )
    if status != 200:
        LOG.warning("SendUserCascadeMessage HTTP %s failed (cid=%s): %s", status, cascade_id, err[:240])
        return None

    LOG.info("Antigravity API SendUserCascadeMessage ok cid=%s model=%s", cascade_id, model or "default")
    return {
        "ok": True,
        "sent": True,
        "new_conversation": False,
        "conversation_id": cascade_id,
        "fallback_clipboard": False,
        "background": True,
        "transport": "api",
        "message": "Prompt enviado al chat de Antigravity",
    }
