"""Read-only Git repository intelligence MCP server..........

The server never stages, commits, checks out, resets, or writes repository files.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("repository-intelligence")
SERVER_DIR = Path(__file__).resolve().parents[2]
DEFAULT_ROOT = SERVER_DIR.parent
EXCLUDED_DIRS = {
    ".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build",
    ".angular", "coverage", "chroma_db", "uploads", "data",
}
MAX_FILE_BYTES = 1_000_000


def repository_root() -> Path:
    configured = os.getenv("GIT_REPOSITORY_ROOT", str(DEFAULT_ROOT)).strip()
    candidate = Path(configured).expanduser()
    if not candidate.is_absolute():
        candidate = SERVER_DIR / candidate
    return candidate.resolve()


def _run_git(*args: str, timeout: int = 15) -> str:
    root = repository_root()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Configured repository directory does not exist: {root}")
    result = subprocess.run(
        ["git", *args], cwd=str(root), stdin=subprocess.DEVNULL,
        capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout, check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(f"git command exited with status {result.returncode}: {detail or 'no details'}")
    return result.stdout.strip()


def _safe_repo_path(relative_path: str) -> Path:
    if not relative_path or "\x00" in relative_path:
        raise ValueError("A repository-relative file path is required.")
    root = repository_root()
    candidate = (root / relative_path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        raise ValueError("Path must remain inside the configured repository.")
    if candidate.is_dir():
        raise ValueError("The supplied path points to a directory, not a file.")
    return candidate


def _validate_ref(ref: str, label: str) -> str:
    ref = (ref or "").strip()
    if not ref or ref.startswith("-") or not re.fullmatch(r"[A-Za-z0-9_./-]+", ref):
        raise ValueError(f"Invalid {label} Git reference.")
    return ref


@mcp.tool()
def get_repository_status() -> dict[str, Any]:
    """Return the current Git branch, HEAD commit, and working-tree status (read-only)."""
    try:
        branch = _run_git("branch", "--show-current")
        commit = _run_git("rev-parse", "--short", "HEAD")
        status = _run_git("status", "--short", "--branch")
        return {
            "repository": str(repository_root()),
            "branch": branch or "(detached HEAD)",
            "head": commit,
            "working_tree": status,
            "has_changes": any(line and not line.startswith("##") for line in status.splitlines()),
        }
    except Exception as exc:
        return {"error": str(exc), "repository": str(repository_root())}


@mcp.tool()
def search_code(query: str, max_results: int = 12) -> dict[str, Any]:
    """Search tracked repository source files for a literal text query; returns file, line, and matching code."""
    query = (query or "").strip()
    if len(query) < 2:
        return {"error": "Search query must contain at least two characters."}
    max_results = max(1, min(int(max_results), 30))
    try:
        output = _run_git("grep", "-n", "-I", "-F", "-e", query, "--", ".", timeout=25)
        matches = []
        for line in output.splitlines():
            # git grep output: path:line:content. Split only twice to preserve colons in code.
            parts = line.split(":", 2)
            if len(parts) != 3:
                continue
            matches.append({"file": parts[0], "line": int(parts[1]), "text": parts[2][:500]})
            if len(matches) >= max_results:
                break
        return {"query": query, "matches": matches, "truncated": len(matches) >= max_results}
    except RuntimeError as exc:
        # git grep returns exit code 1 for a valid search with no matches.
        if "status 1" in str(exc).lower():
            return {"query": query, "matches": [], "truncated": False}
        detail = str(exc)
        if "status 1" in detail.lower():
            return {"query": query, "matches": [], "truncated": False}
        return {"error": detail, "query": query}
    except Exception as exc:
        return {"error": str(exc), "query": query}


@mcp.tool()
def read_repository_file(path: str, start_line: int = 1, max_lines: int = 160) -> dict[str, Any]:
    """Read a text file from the configured repository using a repository-relative path."""
    try:
        target = _safe_repo_path(path)
        if not target.exists():
            return {"error": f"File not found: {path}"}
        if target.stat().st_size > MAX_FILE_BYTES:
            return {"error": "File is larger than the 1 MB read limit."}
        content = target.read_text(encoding="utf-8")
        lines = content.splitlines()
        start = max(1, int(start_line))
        count = max(1, min(int(max_lines), 300))
        selected = lines[start - 1:start - 1 + count]
        return {
            "path": path,
            "start_line": start,
            "end_line": start + len(selected) - 1 if selected else start - 1,
            "total_lines": len(lines),
            "content": "\n".join(f"{start + i}: {line}" for i, line in enumerate(selected)),
            "truncated": start - 1 + count < len(lines),
        }
    except UnicodeDecodeError:
        return {"error": "The requested file is not valid UTF-8 text."}
    except Exception as exc:
        return {"error": str(exc)}


@mcp.tool()
def get_file_history(path: str, limit: int = 8) -> dict[str, Any]:
    """Return recent Git commits that changed a repository-relative file path."""
    try:
        _safe_repo_path(path)
        limit = max(1, min(int(limit), 20))
        output = _run_git("log", f"-{limit}", "--format=%h%x09%ad%x09%s", "--date=short", "--", path)
        commits = []
        for line in output.splitlines():
            parts = line.split("\t", 2)
            if len(parts) == 3:
                commits.append({"commit": parts[0], "date": parts[1], "subject": parts[2]})
        return {"path": path, "commits": commits}
    except Exception as exc:
        return {"error": str(exc), "path": path}


@mcp.tool()
def compare_branches(base: str, head: str) -> dict[str, Any]:
    """Compare two existing Git branches or refs and return changed-file summary and diff statistics (read-only)."""
    try:
        base_ref = _validate_ref(base, "base")
        head_ref = _validate_ref(head, "head")
        _run_git("rev-parse", "--verify", f"{base_ref}^{{commit}}")
        _run_git("rev-parse", "--verify", f"{head_ref}^{{commit}}")
        stat = _run_git("diff", "--stat", "--no-ext-diff", f"{base_ref}...{head_ref}", "--")
        names = _run_git("diff", "--name-status", "--no-ext-diff", f"{base_ref}...{head_ref}", "--")
        files = []
        for line in names.splitlines():
            parts = line.split("\t", 1)
            if len(parts) == 2:
                files.append({"change": parts[0], "file": parts[1]})
        return {"base": base_ref, "head": head_ref, "files": files, "stat": stat}
    except Exception as exc:
        return {"error": str(exc), "base": base, "head": head}


if __name__ == "__main__":
    mcp.run(transport="stdio")
