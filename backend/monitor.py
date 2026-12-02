"""Read-only real-time monitor for Antigravity Desktop App projects, conversations, tasks, agents, and plans."""

from __future__ import annotations

import html
import json
import os
import re
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from markdown_it import MarkdownIt

ANTIGRAVITY_DIR = Path.home() / ".gemini" / "antigravity"
BRAIN_DIR = ANTIGRAVITY_DIR / "brain"
DB_PATH = ANTIGRAVITY_DIR / "conversation_summaries.db"
PROJECTS_DIR = Path.home() / ".gemini" / "config" / "projects"

UUID_RE = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
CHECKBOX_RE = re.compile(r"^\s*[-*]\s*\[([ xX/\-])\]\s+(.+)$")

_MD = MarkdownIt("commonmark", {"html": False, "breaks": True, "linkify": False}).enable(
    ["table", "strikethrough"]
)


def _decode_file_uri(uri: str) -> str:
    if not uri:
        return ""
    try:
        parsed = urlparse(uri)
        if parsed.scheme == "file":
            p = unquote(parsed.path)
            if len(p) >= 3 and p[0] == "/" and p[2] == ":":
                p = p[1:]
            return p.replace("/", "\\")
    except Exception:
        pass
    return uri


def _parse_iso_ts(raw: str) -> float:
    if not raw:
        return 0.0
    s = raw.strip()
    try:
        # Normalize SQLite timestamps like "2026-11-23 05:09:35.0855621+00:00"
        s = s.replace(" ", "T")
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        # Trim sub-microsecond 7th fractional digit if present
        m = re.match(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})\.(\d+)([+-]\d{2}:\d{2})?$", s)
        if m:
            frac = m.group(2)[:6].ljust(6, "0")
            tz = m.group(3) or "+00:00"
            s = f"{m.group(1)}.{frac}{tz}"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return 0.0


def _parse_tool_arg(val: Any) -> Any:
    """Antigravity transcript tool_calls store args as JSON-encoded strings inside args dict."""
    if isinstance(val, str):
        s = val.strip()
        if (s.startswith('"') and s.endswith('"')) or (s.startswith("[") and s.endswith("]")) or (
            s.startswith("{") and s.endswith("}")
        ):
            try:
                return json.loads(s)
            except Exception:
                return val
    return val


def _clean_snippet(text: str, max_len: int = 160) -> str:
    if not text:
        return ""
    # Strip <USER_REQUEST> wrappers if any
    m = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", text, re.S)
    if m:
        text = m.group(1)
    # Remove markdown links, code fences, headings
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", text)
    text = re.sub(r"[#*_`>]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        return text[: max_len - 1].rstrip() + "…"
    return text


def _describe_tool_call(name: str, args: dict[str, Any]) -> tuple[str, bool, str]:
    """Return (human_spanish_activity, waiting_for_user, waiting_reason)."""
    if name == "update_focus":
        focus = str(_parse_tool_arg(args.get("focus", "")) or "").strip()
        return (focus or "Trabajando..."), False, ""
    if name == "update_steps":
        return "Actualizando lista de tareas", False, ""
    if name == "ask_question":
        return "Esperando tu respuesta", True, "El agente te hizo una pregunta"
    if name == "run_command":
        summary = str(_parse_tool_arg(args.get("toolSummary", "")) or "").strip()
        if summary:
            return f"Ejecutando: {summary}", False, ""
        cmd = str(_parse_tool_arg(args.get("CommandLine", "")) or "").strip()
        return f"Ejecutando comando: {_clean_snippet(cmd, 60)}", False, ""
    if name in ("read_file", "view_file"):
        path = str(_parse_tool_arg(args.get("Path", args.get("AbsolutePath", ""))) or "")
        bn = os.path.basename(path) if path else "archivo"
        return f"Leyendo {bn}", False, ""
    if name in ("write_file", "edit_file"):
        path = str(_parse_tool_arg(args.get("Path", "")) or "")
        bn = os.path.basename(path) if path else "archivo"
        meta = _parse_tool_arg(args.get("ArtifactMetadata"))
        if isinstance(meta, dict) and meta.get("RequestFeedback"):
            return f"Plan listo para revisión ({bn})", True, f"Plan listo: {bn}"
        verb = "Escribiendo" if name == "write_file" else "Editando"
        return f"{verb} {bn}", False, ""
    if name == "invoke_subagent":
        role = str(_parse_tool_arg(args.get("Role", "")) or "").strip()
        return f"Lanzando agente: {role or 'subagente'}", False, ""
    if name == "swarm":
        action = str(_parse_tool_arg(args.get("action", "")) or "").strip()
        wname = str(_parse_tool_arg(args.get("name", "")) or "").strip()
        return f"Enjambre ({action}): {wname}".strip(": "), False, ""
    if name == "search_web":
        q = str(_parse_tool_arg(args.get("query", "")) or "").strip()
        return f"Buscando en web: {_clean_snippet(q, 55)}", False, ""
    if name == "call_mcp_tool":
        srv = str(_parse_tool_arg(args.get("ServerName", "")) or "")
        tn = str(_parse_tool_arg(args.get("ToolName", "")) or "")
        return f"Herramienta MCP: {srv}/{tn}".strip("/"), False, ""
    return f"Usando {name}", False, ""


def _human_model_name(raw_model: str) -> str:
    if not raw_model:
        return ""
    mapping = {
        "gemini-4-neon-xhigh": "Gemini 4 Neon (XHigh)",
        "gemini-4-neon-high": "Gemini 4 Neon (High)",
        "gemini-4-neon-medium": "Gemini 4 Neon (Med)",
        "gemini-4-neon-low": "Gemini 4 Neon (Low)",
        "gemini-4-argon-high": "Gemini 4 Argon",
        "gemini-4-hydrogen-high": "Gemini 4 Hydrogen",
        "gemini-3.8-flash-high": "Gemini 3.8 Flash",
        "claude-opus-5-5-high": "Claude Opus 5.5",
        "claude-sonnet-5-5-high": "Claude Sonnet 5.5",
    }
    if raw_model in mapping:
        return mapping[raw_model]
    return raw_model.replace("-", " ").title()


@dataclass
class TranscriptState:
    size: int = 0
    mtime: float = 0.0
    offset: int = 0
    last_step_index: int = -1
    last_step_type: str = ""
    last_step_status: str = ""
    last_step_has_tools: bool = False
    last_step_ts: float = 0.0
    pending_tool_results: int = 0
    focus: str = ""
    focus_ts: float = 0.0
    steps: list[dict[str, str]] = field(default_factory=list)
    focus_phases: list[str] = field(default_factory=list)
    active_bg_tasks: set[str] = field(default_factory=set)
    last_tool_activity: str = ""
    last_tool_ts: float = 0.0
    last_tool_name: str = ""
    last_command_text: str = ""
    last_file_text: str = ""
    last_response: str = ""
    last_user_prompt: str = ""
    last_user_ts: float = 0.0
    waiting_for_user: bool = False
    waiting_reason: str = ""
    model: str = ""
    subagent_roles: dict[str, str] = field(default_factory=dict)
    pending_subagent_roles: list[str] = field(default_factory=list)
    swarm_members: dict[str, dict[str, str]] = field(default_factory=dict)


@dataclass
class TrackedRun:
    started_at: float
    title: str
    project_name: str
    idle_since: float | None = None
    last_step_count: int = 0


class AntigravityMonitor:
    """Polls Antigravity Desktop App's local SQLite summary DB, projects, transcripts, and plan artifacts."""

    def __init__(self, include_cli: bool = False) -> None:
        self.include_cli = include_cli
        self._projects_cache: dict[str, dict[str, Any]] = {}
        self._projects_loaded_at: float = 0.0
        self._transcript_cache: dict[str, TranscriptState] = {}
        self._artifact_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}

        # Completion detection state
        self._initialized: bool = False
        self._tracked_runs: dict[str, TrackedRun] = {}
        self._recent_completions: list[dict[str, Any]] = []
        self._finished_at: dict[str, float] = {}
        self._debounce_seconds: float = 0.75

    def _load_projects(self, force: bool = False) -> dict[str, dict[str, Any]]:
        now = time.time()
        if not force and (now - self._projects_loaded_at) < 15.0 and self._projects_cache:
            return self._projects_cache

        projects: dict[str, dict[str, Any]] = {
            "outside-of-project": {
                "id": "outside-of-project",
                "name": "Sin proyecto",
                "folder_path": "",
                "is_sidecar": False,
            }
        }
        if PROJECTS_DIR.exists():
            for fp in PROJECTS_DIR.glob("*.json"):
                try:
                    data = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
                    pid = str(data.get("id") or fp.stem)
                    is_sidecar = bool(data.get("sidecar"))
                    resources = (data.get("projectResources") or {}).get("resources") or []
                    folder_path = ""
                    if resources and isinstance(resources, list):
                        uri = resources[0].get("folderUri", "")
                        folder_path = _decode_file_uri(uri)
                    name = str(data.get("name") or (os.path.basename(folder_path) if folder_path else pid[:8]))
                    projects[pid] = {
                        "id": pid,
                        "name": name,
                        "folder_path": folder_path,
                        "is_sidecar": is_sidecar,
                    }
                except Exception:
                    continue
        self._projects_cache = projects
        self._projects_loaded_at = now
        return projects

    def _query_db(self) -> list[dict[str, Any]]:
        if not DB_PATH.exists():
            return []
        for attempt in range(2):
            conn = None
            try:
                conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=0.8)
                conn.row_factory = sqlite3.Row
                cur = conn.cursor()
                rows = cur.execute(
                    """
                    SELECT
                        conversation_id,
                        title,
                        preview,
                        step_count,
                        last_modified_time,
                        workspace_uris,
                        status,
                        source,
                        project_id,
                        agent_name,
                        parent_conversation_id,
                        nesting_depth,
                        not_fully_idle,
                        killed,
                        last_user_input_time
                    FROM conversation_summaries
                    ORDER BY last_modified_time DESC
                    LIMIT 400
                    """
                ).fetchall()
                return [dict(r) for r in rows]
            except sqlite3.OperationalError:
                if attempt == 0:
                    time.sleep(0.08)
            except Exception:
                return []
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
        return []

    def _update_transcript_state(self, cid: str, force_read: bool = False) -> TranscriptState:
        st = self._transcript_cache.get(cid)
        if st is None:
            st = TranscriptState()
            self._transcript_cache[cid] = st

        tpath = BRAIN_DIR / cid / ".system_generated" / "logs" / "transcript.jsonl"
        if not tpath.exists():
            return st

        try:
            stat = tpath.stat()
        except OSError:
            return st

        # On Windows NTFS, open file writes may lag stat() metadata briefly; always check tail when running
        if not force_read and stat.st_size == st.size and stat.st_mtime == st.mtime:
            return st

        # File truncated/recreated -> reset offset
        if stat.st_size < st.offset:
            st = TranscriptState()
            self._transcript_cache[cid] = st

        try:
            with tpath.open("rb") as f:
                f.seek(st.offset)
                raw_chunk = f.read()
        except OSError:
            return st

        if not raw_chunk:
            st.size = stat.st_size
            st.mtime = stat.st_mtime
            return st

        # Only consume up to the last complete newline so partial writes never corrupt parsing
        last_nl = raw_chunk.rfind(b"\n")
        if last_nl == -1:
            return st

        complete_bytes = raw_chunk[: last_nl + 1]
        st.offset = st.offset + len(complete_bytes)
        st.size = max(stat.st_size, st.offset)
        st.mtime = stat.st_mtime

        for raw_line in complete_bytes.decode("utf-8", errors="replace").splitlines():
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            try:
                obj = json.loads(raw_line)
            except Exception:
                continue

            sidx = obj.get("step_index")
            if isinstance(sidx, int) and sidx > st.last_step_index:
                st.last_step_index = sidx

            step_type = obj.get("type", "")
            step_status = str(obj.get("status") or "DONE")
            step_ts = _parse_iso_ts(obj.get("created_at", ""))
            content = obj.get("content", "") or ""
            tool_calls = obj.get("tool_calls") or []

            st.last_step_type = step_type
            st.last_step_status = step_status
            st.last_step_has_tools = bool(tool_calls)
            if step_ts > 0:
                st.last_step_ts = step_ts

            if step_type == "USER_INPUT":
                st.pending_tool_results = 0
                if "<SYSTEM_MESSAGE>" in content and "finished with result:" in content:
                    # Background task wakeup notification
                    m_tid = re.search(r'Task id "([^"]+)" finished', content)
                    if m_tid:
                        st.active_bg_tasks.discard(m_tid.group(1))
                    else:
                        st.active_bg_tasks.clear()
                else:
                    # Genuine new user prompt starts a fresh turn: clear previous turn's old checklist & phases
                    st.last_user_prompt = _clean_snippet(content, 160)
                    st.last_user_ts = step_ts
                    st.waiting_for_user = False
                    st.waiting_reason = ""
                    st.steps = []
                    st.focus_phases = []
                    st.active_bg_tasks.clear()
                    st.last_tool_name = ""
                    st.last_tool_activity = ""
                    st.last_command_text = ""
                    st.last_file_text = ""
                continue

            if step_type == "PLANNER_RESPONSE":
                model = obj.get("model", "")
                if model:
                    st.model = model
                if content.strip():
                    st.last_response = _clean_snippet(content, 200)
                st.pending_tool_results = len(tool_calls)
                if tool_calls:
                    for tc in tool_calls:
                        tname = tc.get("name", "")
                        targs = tc.get("args") or {}
                        if tname not in ("update_focus", "update_steps") or not st.last_tool_name:
                            st.last_tool_name = tname
                        st.last_tool_ts = step_ts

                        if tname == "update_focus":
                            focus_val = str(_parse_tool_arg(targs.get("focus", "")) or "").strip()
                            if focus_val:
                                st.focus = focus_val
                                st.focus_ts = step_ts
                                if not st.focus_phases or st.focus_phases[-1] != focus_val:
                                    st.focus_phases.append(focus_val)
                                    st.focus_phases = st.focus_phases[-8:]
                        elif tname == "update_steps":
                            parsed_steps = _parse_tool_arg(targs.get("steps"))
                            if isinstance(parsed_steps, list):
                                clean_steps = []
                                for item in parsed_steps:
                                    if isinstance(item, dict) and item.get("title"):
                                        clean_steps.append(
                                            {
                                                "title": str(item.get("title", "")).strip(),
                                                "status": str(item.get("status", "pending")).strip(),
                                            }
                                        )
                                if clean_steps:
                                    st.steps = clean_steps
                        elif tname == "run_command":
                            summary = str(_parse_tool_arg(targs.get("toolSummary", "")) or "").strip()
                            cmd = str(_parse_tool_arg(targs.get("CommandLine", "")) or "").strip()
                            first_cmd_line = cmd.splitlines()[0].strip() if cmd else ""
                            st.last_command_text = summary or _clean_snippet(first_cmd_line, 55) or "terminal"
                        elif tname in ("read_file", "view_file", "write_file", "edit_file"):
                            p_val = str(_parse_tool_arg(targs.get("Path", targs.get("AbsolutePath", ""))) or "")
                            st.last_file_text = os.path.basename(p_val) if p_val else "archivo"
                        elif tname == "invoke_subagent":
                            role = str(_parse_tool_arg(targs.get("Role", "")) or "").strip()
                            t_type = str(_parse_tool_arg(targs.get("TypeName", "")) or "").strip()
                            label = role or t_type or "Subagente"
                            st.pending_subagent_roles.append(label)
                        elif tname == "swarm":
                            action = str(_parse_tool_arg(targs.get("action", "")) or "").strip()
                            wname = str(_parse_tool_arg(targs.get("name", "")) or "").strip()
                            wbrief = str(_parse_tool_arg(targs.get("brief", "")) or "").strip()
                            if action == "add" and wname:
                                st.swarm_members[wname] = {
                                    "name": wname,
                                    "brief": _clean_snippet(wbrief, 100),
                                    "status": "working",
                                }
                            elif action == "kill" and wname and wname in st.swarm_members:
                                st.swarm_members[wname]["status"] = "killed"

                        act, waiting, reason = _describe_tool_call(tname, targs)
                        if tname not in ("update_steps", "update_focus"):
                            st.last_tool_activity = act
                        if waiting:
                            st.waiting_for_user = True
                            st.waiting_reason = reason
                else:
                    # Pure text response (no tool calls) -> end of turn unless waiting on a background task
                    if st.last_tool_name != "ask_question":
                        st.waiting_for_user = False
                        st.waiting_reason = ""
                continue

            if step_type == "GENERIC":
                if st.pending_tool_results > 0:
                    st.pending_tool_results -= 1
                if content:
                    if "Tool is running as a background task with task id:" in content:
                        m_bg = re.search(r"task id:\s*([^\s\r\n]+)", content)
                        if m_bg:
                            st.active_bg_tasks.add(m_bg.group(1).strip())
                    if st.pending_subagent_roles:
                        uuids = UUID_RE.findall(content)
                        if uuids and ("conversation" in content.lower() or "subagent" in content.lower() or "launched" in content.lower()):
                            role_label = st.pending_subagent_roles.pop(0)
                            st.subagent_roles[uuids[0].lower()] = role_label

        # Fallback: parse task.md checkboxes if update_steps hasn't been used
        if not st.steps:
            task_md = BRAIN_DIR / cid / "task.md"
            if task_md.exists():
                st.steps = self._parse_task_markdown(task_md)

        return st

    def _parse_task_markdown(self, path: Path) -> list[dict[str, str]]:
        steps: list[dict[str, str]] = []
        try:
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                m = CHECKBOX_RE.match(line)
                if not m:
                    continue
                mark, title = m.group(1).lower(), m.group(2).strip()
                if mark == "x":
                    status = "done"
                elif mark == "/":
                    status = "in_progress"
                elif mark == "-":
                    status = "skipped"
                else:
                    status = "pending"
                steps.append({"title": _clean_snippet(title, 90), "status": status})
        except Exception:
            pass
        return steps[:20]

    def _discover_artifacts(self, cid: str, workspace_path: str = "") -> list[dict[str, Any]]:
        cdir = BRAIN_DIR / cid
        now = time.time()
        cached = self._artifact_cache.get(cid)
        if cached and (now - cached[0]) < 4.0:
            return cached[1]

        artifacts: list[dict[str, Any]] = []
        if cdir.exists():
            try:
                for entry in cdir.iterdir():
                    if not entry.is_file():
                        continue
                    name = entry.name
                    lower = name.lower()
                    if lower.endswith(".metadata.json"):
                        continue
                    if not (lower.endswith(".md") or lower.endswith(".html")):
                        continue

                    meta_path = cdir / f"{name}.metadata.json"
                    meta: dict[str, Any] = {}
                    if meta_path.exists():
                        try:
                            meta = json.loads(meta_path.read_text(encoding="utf-8", errors="replace"))
                        except Exception:
                            meta = {}

                    request_feedback = bool(meta.get("requestFeedback"))
                    user_facing = bool(meta.get("userFacing", True))
                    summary = str(meta.get("summary") or "").strip()
                    is_plan = request_feedback or ("plan" in lower) or ("roadmap" in lower)
                    try:
                        mtime = entry.stat().st_mtime
                    except OSError:
                        mtime = 0.0

                    score = 0
                    if request_feedback:
                        score += 100
                    if "plan" in lower:
                        score += 60
                    if lower.endswith(".md"):
                        score += 20
                    if user_facing:
                        score += 15

                    artifacts.append(
                        {
                            "name": name,
                            "path": str(entry),
                            "kind": "plan" if is_plan else ("html" if lower.endswith(".html") else "doc"),
                            "request_feedback": request_feedback,
                            "user_facing": user_facing,
                            "summary": _clean_snippet(summary, 220),
                            "updated_at": mtime,
                            "score": score,
                        }
                    )
            except OSError:
                pass

        # Also check workspace root for standard implementation_plan.md / PLAN.md if no brain plan found
        if workspace_path and not any(a["kind"] == "plan" for a in artifacts):
            wp = Path(workspace_path)
            if wp.exists():
                for candidate in ("implementation_plan.md", "PLAN.md", "plan.md"):
                    cp = wp / candidate
                    if cp.is_file():
                        try:
                            mtime = cp.stat().st_mtime
                        except OSError:
                            mtime = 0.0
                        artifacts.append(
                            {
                                "name": f"{candidate} (workspace)",
                                "path": str(cp),
                                "kind": "plan",
                                "request_feedback": False,
                                "user_facing": True,
                                "summary": "Archivo de plan en el espacio de trabajo del proyecto",
                                "updated_at": mtime,
                                "score": 50,
                            }
                        )
                        break

        artifacts.sort(key=lambda a: (a["score"], a["updated_at"]), reverse=True)
        self._artifact_cache[cid] = (now, artifacts)
        return artifacts

    def read_artifact(self, path_str: str) -> dict[str, Any]:
        """Read a Markdown/HTML plan or artifact file and render it cleanly for the in-app Plan Viewer."""
        p = Path(path_str)
        if not p.exists() or not p.is_file():
            return {"ok": False, "error": "Archivo no encontrado", "path": path_str}

        # Security check: allow only files under ~/.gemini/antigravity/brain or existing workspace .md/.html
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return {"ok": False, "error": str(exc), "path": path_str}

        meta: dict[str, Any] = {}
        meta_path = p.with_name(p.name + ".metadata.json")
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                meta = {}

        if p.suffix.lower() == ".md":
            rendered = _MD.render(text)
            # Enhance GitHub checkboxes visually
            rendered = rendered.replace("<li>[x] ", '<li class="md-check done"><span class="chk">✓</span> ')
            rendered = rendered.replace("<li>[X] ", '<li class="md-check done"><span class="chk">✓</span> ')
            rendered = rendered.replace("<li>[/] ", '<li class="md-check active"><span class="chk">◐</span> ')
            rendered = rendered.replace("<li>[ ] ", '<li class="md-check todo"><span class="chk">○</span> ')
            content_type = "markdown"
        else:
            rendered = f"<pre class='raw-preview'>{html.escape(text[:25000])}</pre>"
            content_type = "html"

        return {
            "ok": True,
            "name": p.name,
            "path": str(p),
            "folder": str(p.parent),
            "content_type": content_type,
            "html": rendered,
            "summary": str(meta.get("summary") or ""),
            "request_feedback": bool(meta.get("requestFeedback")),
        }

    def poll(self) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Poll current Antigravity Desktop state and return (snapshot_dict, new_notification_events)."""
        projects_map = self._load_projects()
        rows = self._query_db()
        now = time.time()

        mains: list[dict[str, Any]] = []
        children_by_parent: dict[str, list[dict[str, Any]]] = {}

        for r in rows:
            src = r.get("source") or ""
            if not self.include_cli and src == "CORTEX_TRAJECTORY_SOURCE_CLI":
                continue

            pid = r.get("project_id") or "outside-of-project"
            pinfo = projects_map.get(pid)
            if pinfo and pinfo.get("is_sidecar"):
                continue

            parent_id = (r.get("parent_conversation_id") or "").strip()
            nesting = int(r.get("nesting_depth") or 0)
            if parent_id or nesting > 0:
                if parent_id:
                    children_by_parent.setdefault(parent_id, []).append(r)
            else:
                mains.append(r)

        # Parse transcripts for all running conversations + top 35 recent conversations
        parsed_convs: list[dict[str, Any]] = []
        active_conv_ids: set[str] = set()
        new_events: list[dict[str, Any]] = []

        for idx, r in enumerate(mains):
            cid = r["conversation_id"]
            pid = r.get("project_id") or "outside-of-project"
            pinfo = projects_map.get(pid)

            workspace_path = ""
            try:
                uris = json.loads(r.get("workspace_uris") or "[]")
                if isinstance(uris, list) and uris:
                    workspace_path = _decode_file_uri(uris[0])
            except Exception:
                pass

            if pinfo:
                project_name = pinfo["name"]
                if not workspace_path:
                    workspace_path = pinfo.get("folder_path", "")
            else:
                project_name = os.path.basename(workspace_path) if workspace_path else "Sin proyecto"

            raw_status = r.get("status") or "CASCADE_RUN_STATUS_IDLE"
            not_fully_idle = bool(r.get("not_fully_idle"))
            killed = bool(r.get("killed"))
            step_count = int(r.get("step_count") or 0)
            last_mod_ts = _parse_iso_ts(r.get("last_modified_time") or "")
            last_user_ts = _parse_iso_ts(r.get("last_user_input_time") or "")
            db_is_running = (raw_status == "CASCADE_RUN_STATUS_RUNNING" or not_fully_idle) and not killed

            title = (r.get("title") or "").strip()
            preview = _clean_snippet(r.get("preview") or "", 140)
            if not title:
                title = preview[:64] if preview else f"Conversación {cid[:8]}"

            should_deep_parse = db_is_running or idx < 35
            tstate = (
                self._update_transcript_state(cid, force_read=(db_is_running or idx < 10))
                if should_deep_parse
                else TranscriptState()
            )
            if tstate.last_step_index + 1 > step_count:
                step_count = tstate.last_step_index + 1
            if tstate.last_step_ts > last_mod_ts:
                last_mod_ts = tstate.last_step_ts
            artifacts = self._discover_artifacts(cid, workspace_path) if should_deep_parse else []

            # Subagents belonging to this conversation
            raw_children = children_by_parent.get(cid, [])
            agents: list[dict[str, Any]] = []
            active_agent_count = 0

            for ch in raw_children[:12]:
                ch_id = ch["conversation_id"]
                ch_db_running = (
                    (ch.get("status") == "CASCADE_RUN_STATUS_RUNNING" or bool(ch.get("not_fully_idle")))
                    and not bool(ch.get("killed"))
                )
                ch_tstate = (
                    self._update_transcript_state(ch_id, force_read=(ch_db_running or db_is_running))
                    if (ch_db_running or db_is_running or idx < 12)
                    else TranscriptState()
                )
                ch_finished_in_tx = (
                    ch_tstate.last_step_type == "PLANNER_RESPONSE"
                    and ch_tstate.last_step_status == "DONE"
                    and not ch_tstate.last_step_has_tools
                    and not ch_tstate.active_bg_tasks
                )
                ch_running = ch_db_running and not ch_finished_in_tx
                if ch_running:
                    active_agent_count += 1
                role_label = (
                    tstate.subagent_roles.get(ch_id.lower())
                    or (ch.get("title") or "").strip()
                    or (ch.get("agent_name") or "").strip()
                    or "Subagente"
                )
                ch_activity = (
                    ch_tstate.focus
                    or ch_tstate.last_tool_activity
                    or _clean_snippet(ch_tstate.last_response, 90)
                    or ("Trabajando..." if ch_running else "Finalizado")
                )
                agents.append(
                    {
                        "id": ch_id,
                        "role": role_label,
                        "type": ch.get("agent_name") or "agent",
                        "is_running": ch_running,
                        "killed": bool(ch.get("killed")),
                        "step_count": max(int(ch.get("step_count") or 0), ch_tstate.last_step_index + 1),
                        "activity": ch_activity,
                        "last_modified_ts": max(
                            _parse_iso_ts(ch.get("last_modified_time") or ""),
                            ch_tstate.last_step_ts,
                        ),
                    }
                )

            # Determine authoritative running state combining DB + live transcript end-of-turn signal
            tx_age = (now - tstate.mtime) if tstate.mtime > 0 else 999999.0
            turn_finished_in_tx = (
                tstate.last_step_type == "PLANNER_RESPONSE"
                and tstate.last_step_status == "DONE"
                and not tstate.last_step_has_tools
                and not tstate.active_bg_tasks
                and active_agent_count == 0
                and tx_age >= 0.4
            )
            paused_on_question = (
                tstate.last_tool_name == "ask_question"
                and tstate.last_step_type != "USER_INPUT"
            )
            tx_actively_stepping = (
                not killed
                and not turn_finished_in_tx
                and not paused_on_question
                and tx_age < 25.0
                and tstate.last_step_type in ("USER_INPUT", "GENERIC", "PLANNER_RESPONSE")
            )

            if killed or turn_finished_in_tx or paused_on_question:
                is_running = False
            elif db_is_running or tx_actively_stepping:
                is_running = True
            else:
                is_running = False

            # Include declared swarm workers if not already listed
            for wname, winfo in tstate.swarm_members.items():
                if not any(a["role"] == wname for a in agents):
                    agents.append(
                        {
                            "id": f"swarm:{wname}",
                            "role": wname,
                            "type": "swarm",
                            "is_running": is_running and winfo.get("status") == "working",
                            "killed": winfo.get("status") == "killed",
                            "step_count": 0,
                            "activity": winfo.get("brief") or "Agente de enjambre",
                            "last_modified_ts": last_mod_ts,
                        }
                    )

            # Check if a plan artifact is awaiting feedback since last user input
            plan_artifact = artifacts[0] if artifacts else None
            effective_user_ts = max(last_user_ts, tstate.last_user_ts)
            plan_needs_review = bool(
                plan_artifact
                and plan_artifact.get("request_feedback")
                and plan_artifact.get("updated_at", 0) >= max(0.0, effective_user_ts - 5.0)
            )
            waiting_for_user = paused_on_question or tstate.waiting_for_user or (not is_running and plan_needs_review)
            waiting_reason = tstate.waiting_reason or ("Plan listo para revisión" if plan_needs_review else "")

            # Build live task list: use update_steps if present in this turn, otherwise synthesize from focus_phases!
            if tstate.steps:
                steps = [dict(s) for s in tstate.steps]
                # If the conversation finished its turn cleanly, ensure no steps stay stuck as in_progress/pending
                if not is_running and not waiting_for_user and turn_finished_in_tx:
                    for s in steps:
                        if s.get("status") in ("in_progress", "pending"):
                            s["status"] = "done"
            elif tstate.focus_phases:
                steps = []
                n_phases = len(tstate.focus_phases)
                for p_idx, ph in enumerate(tstate.focus_phases):
                    is_last = p_idx == n_phases - 1
                    st_val = ("in_progress" if is_running else "done") if is_last else "done"
                    steps.append({"title": ph, "status": st_val})
            else:
                steps = []

            steps_total = len(steps)
            steps_done = sum(1 for s in steps if s.get("status") == "done")
            current_task = next(
                (s["title"] for s in steps if s.get("status") == "in_progress"),
                tstate.focus or "",
            )

            # Determine granular live model phase & badge text (for when no plan exists or live status header)
            if not is_running:
                if waiting_for_user:
                    model_phase = "waiting"
                    status_badge = "Esperando respuesta" if not plan_needs_review else "Revisar Plan"
                    activity = waiting_reason or "Esperando tu confirmación"
                    sub_activity = current_task
                else:
                    model_phase = "done"
                    status_badge = "Terminó"
                    activity = tstate.last_response or tstate.focus or preview or "Tarea completada"
                    sub_activity = ""
            else:
                # Model is actively running: distinguish Thinking vs Command vs Editing vs Reading vs Subagent vs Task
                is_thinking_between_steps = (
                    tstate.last_step_type == "USER_INPUT"
                    or (
                        tstate.last_step_type == "GENERIC"
                        and tstate.pending_tool_results <= 0
                        and not tstate.active_bg_tasks
                    )
                )
                tn = tstate.last_tool_name
                if active_agent_count > 0:
                    active_ag = next((a["role"] for a in agents if a["is_running"]), "subagente")
                    model_phase = "agent"
                    status_badge = f"Agente: {_clean_snippet(active_ag, 24)}"
                elif tstate.active_bg_tasks or (not is_thinking_between_steps and tn == "run_command"):
                    model_phase = "command"
                    cmd_lbl = _clean_snippet(tstate.last_command_text or "terminal", 26)
                    status_badge = f"Comando: {cmd_lbl}"
                elif not is_thinking_between_steps and tn in ("edit_file", "write_file"):
                    model_phase = "editing"
                    verb = "Editando" if tn == "edit_file" else "Escribiendo"
                    status_badge = f"{verb}: {_clean_snippet(tstate.last_file_text or 'archivo', 22)}"
                elif not is_thinking_between_steps and tn in ("read_file", "view_file"):
                    model_phase = "reading"
                    status_badge = f"Leyendo: {_clean_snippet(tstate.last_file_text or 'archivo', 22)}"
                elif not is_thinking_between_steps and tn == "search_web":
                    model_phase = "searching"
                    status_badge = "Buscando en web"
                elif not is_thinking_between_steps and tn == "call_mcp_tool":
                    model_phase = "mcp"
                    status_badge = _clean_snippet(tstate.last_tool_activity or "Herramienta MCP", 26)
                elif is_thinking_between_steps:
                    model_phase = "thinking"
                    status_badge = "Pensando..."
                elif current_task:
                    model_phase = "task"
                    status_badge = f"Tarea: {_clean_snippet(current_task, 26)}"
                else:
                    model_phase = "thinking"
                    status_badge = "Pensando..."

                # Primary line shows current task/focus; secondary line shows live tool/command or thinking
                if current_task:
                    activity = f"Ejecutando tarea: {current_task}"
                    if is_thinking_between_steps and tstate.last_tool_activity:
                        sub_activity = f"Pensando · último: {tstate.last_tool_activity}"
                    elif tstate.last_tool_activity and tstate.last_tool_activity != current_task:
                        sub_activity = tstate.last_tool_activity
                    else:
                        sub_activity = "Pensando siguiente paso..."
                else:
                    activity = tstate.last_tool_activity or "Pensando y analizando..."
                    sub_activity = ""

            state_label = "running" if is_running else ("attention" if waiting_for_user else "idle")

            # Track state transitions for completion notifications
            if is_running:
                active_conv_ids.add(cid)
                if cid not in self._tracked_runs:
                    self._tracked_runs[cid] = TrackedRun(
                        started_at=last_user_ts if last_user_ts > 0 else now,
                        title=title,
                        project_name=project_name,
                        idle_since=None,
                        last_step_count=step_count,
                    )
                else:
                    tr = self._tracked_runs[cid]
                    tr.idle_since = None
                    tr.title = title
                    tr.project_name = project_name
                    tr.last_step_count = step_count
            elif self._initialized and cid in self._tracked_runs:
                tr = self._tracked_runs[cid]
                if tr.idle_since is None:
                    tr.idle_since = now
                elif (now - tr.idle_since) >= self._debounce_seconds:
                    # Confirmed transition RUNNING -> IDLE!
                    del self._tracked_runs[cid]
                    ev_kind = "attention" if waiting_for_user else "completed"
                    ev = {
                        "id": f"{cid}:{int(now)}",
                        "conversation_id": cid,
                        "kind": ev_kind,
                        "title": title,
                        "project_name": project_name,
                        "summary": _clean_snippet(waiting_reason or tstate.last_response or tstate.focus or "Finalizó la ejecución", 140),
                        "has_plan": plan_artifact is not None,
                        "plan_path": plan_artifact["path"] if plan_artifact else "",
                        "duration_sec": max(1, int(now - tr.started_at)),
                        "timestamp": now,
                    }
                    new_events.append(ev)
                    self._recent_completions.insert(0, ev)
                    self._recent_completions = self._recent_completions[:20]

            parsed_convs.append(
                {
                    "id": cid,
                    "title": title,
                    "preview": preview,
                    "project_id": pid,
                    "project_name": project_name,
                    "workspace_path": workspace_path,
                    "state": state_label,  # "running" | "attention" | "idle"
                    "model_phase": model_phase,
                    "status_badge": status_badge,
                    "current_task": current_task,
                    "is_running": is_running,
                    "waiting_for_user": waiting_for_user,
                    "waiting_reason": waiting_reason,
                    "activity": activity,
                    "sub_activity": sub_activity,
                    "focus": tstate.focus,
                    "model": _human_model_name(tstate.model),
                    "step_count": step_count,
                    "steps": steps,
                    "steps_total": steps_total,
                    "steps_done": steps_done,
                    "agents": agents,
                    "agents_total": len(agents),
                    "agents_active": active_agent_count,
                    "artifacts": artifacts,
                    "primary_plan": plan_artifact,
                    "has_plan": plan_artifact is not None,
                    "plan_needs_review": plan_needs_review,
                    "last_modified_ts": last_mod_ts,
                    "started_at": self._tracked_runs[cid].started_at if cid in self._tracked_runs else last_user_ts,
                    "source": r.get("source") or "desktop",
                }
            )

        # Clean up any tracked runs that vanished from top 400
        for stale_cid in list(self._tracked_runs.keys()):
            if stale_cid not in active_conv_ids and not any(c["id"] == stale_cid for c in parsed_convs):
                del self._tracked_runs[stale_cid]

        self._initialized = True

        # Group projects with counts, prioritizing projects with active runs then most recent activity
        proj_groups: dict[str, dict[str, Any]] = {}
        for c in parsed_convs:
            pid = c["project_id"]
            if pid not in proj_groups:
                proj_groups[pid] = {
                    "id": pid,
                    "name": c["project_name"],
                    "workspace_path": c["workspace_path"],
                    "running_count": 0,
                    "attention_count": 0,
                    "total_count": 0,
                    "last_modified_ts": c["last_modified_ts"],
                }
            pg = proj_groups[pid]
            pg["total_count"] += 1
            if c["is_running"]:
                pg["running_count"] += 1
            if c["waiting_for_user"]:
                pg["attention_count"] += 1
            if c["last_modified_ts"] > pg["last_modified_ts"]:
                pg["last_modified_ts"] = c["last_modified_ts"]

        sorted_projects = sorted(
            proj_groups.values(),
            key=lambda p: (p["running_count"] > 0, p["attention_count"] > 0, p["last_modified_ts"]),
            reverse=True,
        )

        # Sort conversations: running first, then attention, then most recently modified
        parsed_convs.sort(
            key=lambda c: (c["is_running"], c["waiting_for_user"], c["last_modified_ts"]),
            reverse=True,
        )

        total_running = sum(1 for c in parsed_convs if c["is_running"])
        total_attention = sum(1 for c in parsed_convs if c["waiting_for_user"] and not c["is_running"])
        total_active_agents = sum(c["agents_active"] for c in parsed_convs)

        snapshot = {
            "timestamp": now,
            "summary": {
                "running_count": total_running,
                "attention_count": total_attention,
                "active_agents": total_active_agents,
                "projects_count": len(sorted_projects),
                "conversations_count": len(parsed_convs),
            },
            "projects": sorted_projects,
            "conversations": parsed_convs[:80],
            "recent_completions": self._recent_completions[:8],
        }
        return snapshot, new_events
