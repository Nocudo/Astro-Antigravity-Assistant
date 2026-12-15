"""Automatic GitHub updater for Astro across Windows devices (git and non-git installs)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import py_compile
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from backend.config import get_config_dir
from backend.startup import get_pythonw_executable
from backend.version import APP_VERSION, GITHUB_BRANCH, GITHUB_OWNER, GITHUB_REPO

LOG = logging.getLogger("antigravity_assistant.updater")

_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_VERSION_RE = re.compile(r"""^APP_VERSION\s*=\s*["']([^"']+)["']""", re.MULTILINE)
_ALLOWED_GITHUB_HOSTS = frozenset({"api.github.com", "github.com", "raw.githubusercontent.com"})

PRESERVED_TOP_DIRS = frozenset({".venv", ".git", "models", "__pycache__"})
PRESERVED_EXTENSIONS = frozenset({".lnk", ".log", ".tmp", ".pyc", ".pyo"})
FAILED_SHA_COOLDOWN_SEC = 600.0


def _creation_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def is_valid_sha(sha: str) -> bool:
    """Return True only for a canonical 40-character lowercase git SHA-1 hex string."""
    return bool(_SHA_RE.match((sha or "").strip()))


def validate_github_https_url(url: str) -> str:
    """Ensure update URLs strictly target official GitHub HTTPS endpoints."""
    parsed = urllib.parse.urlparse((url or "").strip())
    if parsed.scheme.lower() != "https" or (parsed.hostname or "").lower() not in _ALLOWED_GITHUB_HOSTS:
        raise ValueError(f"URL de actualización no permitida: {url!r}")
    return url.strip()


def get_update_state_path() -> Path:
    return get_config_dir() / "update_state.json"


def load_update_state(state_path: Path | None = None) -> dict[str, Any]:
    path = state_path or get_update_state_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_update_state(state: dict[str, Any], state_path: Path | None = None) -> None:
    path = state_path or get_update_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def read_version_from_file(version_file: Path, default: str = APP_VERSION) -> str:
    """Parse APP_VERSION from a staged version.py safely without executing untrusted code."""
    if not version_file.is_file():
        return default
    try:
        text = version_file.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return default
    match = _VERSION_RE.search(text)
    return match.group(1).strip() if match else default


def get_git_head_sha(project_root: Path) -> str | None:
    """Return local git HEAD SHA if project_root is a git worktree and git is available."""
    if not (project_root / ".git").exists():
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", str(project_root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            creationflags=_creation_flags(),
            timeout=4,
            check=False,
        )
        if proc.returncode == 0:
            sha = (proc.stdout or "").strip().lower()
            return sha if is_valid_sha(sha) else None
    except Exception:
        pass
    return None


def resolve_effective_local_sha(
    project_root: Path,
    state: dict[str, Any],
    git_head: str | None,
) -> str | None:
    """Resolve currently installed SHA across git-dev, diverged-git, and non-git installs."""
    state_root = str(state.get("project_root") or "").strip()
    root_matches = (not state_root) or (Path(state_root).resolve() == project_root.resolve())
    installed_sha = str(state.get("installed_sha") or "").strip().lower() if root_matches else ""
    base_git_head = str(state.get("base_git_head") or "").strip().lower() if root_matches else ""

    if git_head and is_valid_sha(git_head) and git_head != base_git_head:
        return git_head
    if is_valid_sha(installed_sha):
        return installed_sha
    return git_head if (git_head and is_valid_sha(git_head)) else None


def _fetch_remote_via_api(commits_url: str, timeout_sec: float = 6.0) -> tuple[str, str]:
    req = urllib.request.Request(
        commits_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"AntigravityAssistant/{APP_VERSION}",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        payload = json.loads(resp.read().decode("utf-8", errors="ignore") or "{}")
    sha = str(payload.get("sha") or "").strip().lower()
    if not is_valid_sha(sha):
        raise ValueError(f"SHA remoto inválido: {sha!r}")
    raw_msg = str(((payload.get("commit") or {}).get("message")) or "").strip()
    first_line = raw_msg.splitlines()[0].strip() if raw_msg else ""
    return sha, first_line


def _fetch_remote_via_git(owner: str, repo: str, branch: str, timeout_sec: float = 6.0) -> tuple[str, str]:
    repo_url = f"https://github.com/{owner}/{repo}.git"
    proc = subprocess.run(
        ["git", "ls-remote", "--heads", repo_url, f"refs/heads/{branch}"],
        capture_output=True,
        text=True,
        creationflags=_creation_flags(),
        timeout=timeout_sec,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git ls-remote falló ({proc.returncode})")
    for line in (proc.stdout or "").splitlines():
        parts = line.strip().split()
        if parts and is_valid_sha(parts[0].lower()):
            return parts[0].lower(), ""
    raise ValueError("No se encontró la rama remota en git ls-remote")


def fetch_remote_head(
    owner: str = GITHUB_OWNER,
    repo: str = GITHUB_REPO,
    branch: str = GITHUB_BRANCH,
    commits_url: str | None = None,
    allow_untrusted_urls: bool = False,
    timeout_sec: float = 6.0,
) -> tuple[str, str]:
    """Fetch latest commit (sha, summary) from GitHub main branch with git ls-remote fallback."""
    target_url = commits_url or f"https://api.github.com/repos/{owner}/{repo}/commits/{branch}"
    if not allow_untrusted_urls:
        validate_github_https_url(target_url)
    try:
        return _fetch_remote_via_api(target_url, timeout_sec=timeout_sec)
    except Exception as api_exc:
        if allow_untrusted_urls or commits_url is not None:
            raise api_exc
        return _fetch_remote_via_git(owner, repo, branch, timeout_sec=timeout_sec)


def safe_extract_zip(zip_path: Path, dest_dir: Path) -> Path:
    """Extract a GitHub archive zip securely (blocking Zip-Slip traversal) and return repo root."""
    if dest_dir.exists():
        shutil.rmtree(dest_dir, ignore_errors=True)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest_dir.resolve()

    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            raw_name = member.filename.replace("\\", "/")
            if not raw_name or raw_name.startswith("/") or ":" in raw_name.split("/")[0]:
                raise ValueError(f"Ruta inválida en archivo zip: {member.filename!r}")
            rel_parts = [p for p in raw_name.split("/") if p and p != "."]
            if any(p == ".." for p in rel_parts):
                raise ValueError(f"Intento de traversal en zip: {member.filename!r}")
            target = (dest_resolved / Path(*rel_parts)).resolve() if rel_parts else dest_resolved
            if target != dest_resolved and not target.is_relative_to(dest_resolved):
                raise ValueError(f"Ruta fuera del destino en zip: {member.filename!r}")
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member, "r") as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst, length=65536)

    if (dest_resolved / "app.py").is_file():
        return dest_resolved
    subdirs = [d for d in dest_resolved.iterdir() if d.is_dir()]
    if len(subdirs) == 1 and (subdirs[0] / "app.py").is_file():
        return subdirs[0]
    raise ValueError("El paquete descargado no contiene app.py válido")


def verify_staged_tree(staged_root: Path) -> None:
    """Verify critical entry files exist and all Python modules compile cleanly before applying."""
    required = (staged_root / "app.py", staged_root / "backend" / "__init__.py", staged_root / "ui" / "index.html")
    missing = [str(p.relative_to(staged_root)) for p in required if not p.is_file()]
    if missing:
        raise ValueError(f"Faltan archivos esenciales en actualización: {missing}")

    py_files = [staged_root / "app.py", *sorted((staged_root / "backend").rglob("*.py"))]
    for py_path in py_files:
        py_compile.compile(str(py_path), doraise=True)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _is_preserved_rel_path(rel_posix: str) -> bool:
    parts = [p for p in rel_posix.split("/") if p]
    if not parts:
        return True
    if parts[0] in PRESERVED_TOP_DIRS:
        return True
    return Path(rel_posix).suffix.lower() in PRESERVED_EXTENSIONS


def sync_requirements_if_changed(old_req: Path, new_req: Path, python_exe: Path) -> None:
    """Install updated Python dependencies only when requirements.txt actually changed."""
    if not new_req.is_file() or not python_exe.is_file():
        return
    if old_req.is_file() and _sha256_file(old_req) == _sha256_file(new_req):
        return
    proc = subprocess.run(
        [str(python_exe), "-m", "pip", "install", "-r", str(new_req), "--quiet", "--disable-pip-version-check"],
        capture_output=True,
        text=True,
        creationflags=_creation_flags(),
        timeout=120,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"Error instalando dependencias ({proc.returncode}): {detail}")


def _replace_file_atomic(src: Path, dst: Path) -> None:
    if dst.is_file() and _sha256_file(src) == _sha256_file(dst):
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.upd_tmp")
    shutil.copy2(src, tmp)
    last_exc: Exception | None = None
    for _ in range(4):
        try:
            os.replace(tmp, dst)
            return
        except PermissionError as exc:
            last_exc = exc
            time.sleep(0.08)
    try:
        tmp.unlink(missing_ok=True)
    except OSError:
        pass
    if last_exc is not None:
        raise last_exc


def apply_staged_update(
    staged_root: Path,
    project_root: Path,
    prev_files: list[str] | None = None,
) -> list[str]:
    """Atomically sync staged files into project_root while preserving venv, models, git, and logs."""
    new_files: list[str] = []
    for src in sorted(staged_root.rglob("*")):
        if not src.is_file():
            continue
        rel_posix = src.relative_to(staged_root).as_posix()
        if _is_preserved_rel_path(rel_posix):
            continue
        _replace_file_atomic(src, project_root / Path(*rel_posix.split("/")))
        new_files.append(rel_posix)

    new_set = set(new_files)
    for old_rel in prev_files or []:
        norm = old_rel.replace("\\", "/").strip("/")
        if not norm or norm in new_set or _is_preserved_rel_path(norm):
            continue
        old_target = (project_root / Path(*norm.split("/"))).resolve()
        if old_target.is_relative_to(project_root.resolve()) and old_target.is_file():
            try:
                old_target.unlink()
            except OSError:
                pass
    return new_files


def _resolve_venv_python(project_root: Path) -> Path:
    cand = project_root / ".venv" / "Scripts" / "python.exe"
    return cand if cand.is_file() else Path(sys.executable).resolve()


def _download_archive(archive_url: str, zip_file: Path, timeout_sec: float) -> None:
    req = urllib.request.Request(
        archive_url,
        headers={"User-Agent": f"AntigravityAssistant/{APP_VERSION}"},
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp, zip_file.open("wb") as out_f:
        shutil.copyfileobj(resp, out_f, length=65536)


def _record_up_to_date_state(
    state: dict[str, Any],
    root: Path,
    remote_sha: str,
    local_ver: str,
    git_head: str | None,
    state_path: Path | None,
) -> dict[str, Any]:
    state.update(
        {
            "project_root": str(root),
            "installed_sha": remote_sha,
            "installed_version": local_ver,
            "checked_at": time.time(),
        }
    )
    if "base_git_head" not in state and git_head:
        state["base_git_head"] = git_head
    save_update_state(state, state_path)
    return {"ok": True, "status": "up_to_date", "sha": remote_sha, "version": local_ver}


def _in_failure_cooldown(state: dict[str, Any], remote_sha: str, force: bool) -> bool:
    if force or state.get("last_failed_sha") != remote_sha:
        return False
    return (time.time() - float(state.get("last_failed_at") or 0.0)) < FAILED_SHA_COOLDOWN_SEC


def _install_remote_archive(
    root: Path,
    state: dict[str, Any],
    state_path: Path | None,
    stage_base: Path,
    archive_url: str,
    remote_sha: str,
    commit_msg: str,
    local_ver: str,
    git_head: str | None,
    prev_files_seed: list[str] | None,
    timeout_sec: float,
) -> dict[str, Any]:
    stage_dir = stage_base / remote_sha
    zip_file = stage_base / f"{remote_sha}.zip"
    stage_base.mkdir(parents=True, exist_ok=True)
    try:
        _download_archive(archive_url, zip_file, timeout_sec=timeout_sec)
        staged_root = safe_extract_zip(zip_file, stage_dir)
        verify_staged_tree(staged_root)
        sync_requirements_if_changed(
            old_req=root / "requirements.txt",
            new_req=staged_root / "requirements.txt",
            python_exe=_resolve_venv_python(root),
        )
        prev_files = state.get("installed_files") if isinstance(state.get("installed_files"), list) else prev_files_seed
        installed_files = apply_staged_update(staged_root, root, prev_files=prev_files)
        new_ver = read_version_from_file(staged_root / "backend" / "version.py", local_ver)
        save_update_state(
            {
                "project_root": str(root),
                "installed_sha": remote_sha,
                "installed_version": new_ver,
                "base_git_head": git_head,
                "installed_files": installed_files,
                "checked_at": time.time(),
                "updated_at": time.time(),
            },
            state_path,
        )
        LOG.info("Astro updated cleanly to %s (%s): %s", new_ver, remote_sha[:7], commit_msg)
        return {
            "ok": True,
            "status": "updated",
            "sha": remote_sha,
            "version": new_ver,
            "message": commit_msg,
        }
    except Exception as exc:
        LOG.warning("Astro update failed for %s: %s", remote_sha[:7], exc)
        state.update(
            {
                "project_root": str(root),
                "last_failed_sha": remote_sha,
                "last_failed_at": time.time(),
                "last_error": str(exc),
            }
        )
        save_update_state(state, state_path)
        return {"ok": False, "status": "error", "sha": remote_sha, "version": local_ver, "error": str(exc)}
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)
        try:
            zip_file.unlink(missing_ok=True)
        except OSError:
            pass


def check_and_install_update(
    project_root: Path,
    state_path: Path | None = None,
    staging_root: Path | None = None,
    owner: str = GITHUB_OWNER,
    repo: str = GITHUB_REPO,
    branch: str = GITHUB_BRANCH,
    commits_url: str | None = None,
    archive_url_template: str | None = None,
    allow_untrusted_urls: bool = False,
    force: bool = False,
    prev_files_seed: list[str] | None = None,
    timeout_sec: float = 12.0,
) -> dict[str, Any]:
    """Check GitHub for a newer commit, download zipball safely, validate, and apply atomically."""
    root = project_root.resolve()
    state = load_update_state(state_path)
    git_head = get_git_head_sha(root)
    local_sha = resolve_effective_local_sha(root, state, git_head)
    local_ver = read_version_from_file(root / "backend" / "version.py", APP_VERSION)

    try:
        remote_sha, commit_msg = fetch_remote_head(
            owner=owner,
            repo=repo,
            branch=branch,
            commits_url=commits_url,
            allow_untrusted_urls=allow_untrusted_urls,
            timeout_sec=min(8.0, timeout_sec),
        )
    except Exception as exc:
        LOG.info("Update check skipped/offline: %s", exc)
        return {"ok": False, "status": "offline", "version": local_ver, "error": str(exc)}

    if local_sha == remote_sha:
        return _record_up_to_date_state(state, root, remote_sha, local_ver, git_head, state_path)
    if _in_failure_cooldown(state, remote_sha, force=force):
        return {
            "ok": False,
            "status": "cooldown",
            "sha": remote_sha,
            "version": local_ver,
            "error": "Actualización previa falló recientemente; reintentando más tarde.",
        }

    archive_url = (
        archive_url_template.format(sha=remote_sha)
        if archive_url_template
        else f"https://github.com/{owner}/{repo}/archive/{remote_sha}.zip"
    )
    if not allow_untrusted_urls:
        validate_github_https_url(archive_url)

    return _install_remote_archive(
        root=root,
        state=state,
        state_path=state_path,
        stage_base=staging_root or (get_config_dir() / "staging"),
        archive_url=archive_url,
        remote_sha=remote_sha,
        commit_msg=commit_msg,
        local_ver=local_ver,
        git_head=git_head,
        prev_files_seed=prev_files_seed,
        timeout_sec=timeout_sec,
    )


def spawn_updated_instance(project_root: Path) -> bool:
    """Launch the newly updated Astro process detached with --post-update loop guard."""
    pyw = get_pythonw_executable(project_root)
    app_py = project_root / "app.py"
    if not pyw.is_file() or not app_py.is_file():
        return False
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(
        [str(pyw), str(app_py), "--post-update"],
        cwd=str(project_root),
        creationflags=flags,
        close_fds=True,
    )
    return True
