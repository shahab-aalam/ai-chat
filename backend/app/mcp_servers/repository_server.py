"""Read-only local and remote Git repository intelligence MCP server.

Remote mode uses one explicitly configured GitHub repository. Authentication is
provided by Git's configured credential helper (for example Git Credential
Manager after `gh auth setup-git`); credentials areee never stored by this server.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("repository-intelligence")
logger = logging.getLogger(__name__)
SERVER_DIR = Path(__file__).resolve().parents[2]
DEFAULT_ROOT = SERVER_DIR.parent
MAX_FILE_BYTES = 2_000_000
MAX_TOTAL_DIFF_BYTES = 20_000_000


def repository_root() -> Path:
    configured = os.getenv("GIT_REPOSITORY_ROOT", str(DEFAULT_ROOT)).strip()
    candidate = Path(configured).expanduser()
    if not candidate.is_absolute():
        candidate = SERVER_DIR / candidate
    return candidate.resolve()


def _run_git_at(cwd: Path, *args: str, timeout: int = 30, binary: bool = False):
    if not cwd.exists() or not cwd.is_dir():
        raise ValueError(f"Git directory does not exist: {cwd}")
    git_dir = ["--git-dir", str(cwd)] if (cwd / "HEAD").is_file() and (cwd / "objects").is_dir() else []
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    try:
        result = subprocess.run(
            ["git", *git_dir, *args], cwd=str(cwd), stdin=subprocess.DEVNULL,
            capture_output=True, text=not binary,
            encoding=None if binary else "utf-8",
            errors=None if binary else "replace", timeout=timeout, check=False,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"Git command timed out after {timeout} seconds.") from exc
    if result.returncode != 0:
        detail = result.stderr if binary else (result.stderr or result.stdout)
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", errors="replace")
        raise RuntimeError(f"git command exited with status {result.returncode}: {str(detail).strip() or 'no details'}")
    return result.stdout


def _run_git(*args: str, timeout: int = 15) -> str:
    return _run_git_at(repository_root(), *args, timeout=timeout).strip()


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


def _remote_url() -> str:
    url = os.getenv("GIT_REMOTE_URL", "").strip()
    if not url:
        raise ValueError("GIT_REMOTE_URL is not configured in backend/.env.")
    allow_local = os.getenv("GIT_ALLOW_LOCAL_REMOTE", "false").lower() == "true"
    if allow_local and (url.startswith("file://") or Path(url).expanduser().exists()):
        return url
    if url.startswith("git@github.com:"):
        if not re.fullmatch(r"git@github\.com:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?", url):
            raise ValueError("GIT_REMOTE_URL must identify one GitHub owner/repository path.")
        return url
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "github.com" or parsed.username or parsed.password:
        raise ValueError("GIT_REMOTE_URL must be an HTTPS GitHub URL or git@github.com SSH URL. Do not embed credentials in it.")
    if not re.fullmatch(r"/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?", parsed.path):
        raise ValueError("GIT_REMOTE_URL must identify one GitHub owner/repository path.")
    return url


def _remote_cache_dir() -> Path:
    configured = Path(os.getenv("GIT_CACHE_DIR", str(SERVER_DIR / "git-cache"))).expanduser()
    if not configured.is_absolute():
        configured = SERVER_DIR / configured
    return configured.resolve()


def _remote_repo_dir() -> Path:
    # One remote repository is deliberately supported in this first integration.
    cache = _remote_cache_dir()
    return cache / "github-remote.git"


def _is_empty_clone_scaffold(repo: Path) -> bool:
    expected_directories = {
        ("hooks",), ("info",), ("objects",), ("objects", "info"),
        ("objects", "pack"), ("refs",), ("refs", "heads"),
        ("refs", "remotes"), ("refs", "remotes", "origin"), ("refs", "tags"),
    }
    actual_directories = set()
    for path in repo.rglob("*"):
        if path.is_symlink() or not path.is_dir():
            return False
        actual_directories.add(path.relative_to(repo).parts)
    return actual_directories == expected_directories


def _ensure_remote_fetched(branches: list[str] | None = None) -> dict[str, str]:
    url = _remote_url()
    cache = _remote_cache_dir()
    cache.mkdir(parents=True, exist_ok=True)
    repo = _remote_repo_dir()
    if repo.exists():
        if not repo.is_dir():
            raise ValueError(f"Remote cache path exists but is not a directory: {repo}")
        if not (repo / "HEAD").exists():
            if any(repo.iterdir()) and not _is_empty_clone_scaffold(repo):
                raise ValueError(
                    f"Remote cache path exists but is not a Git repository: {repo}. "
                    "Move the existing folder or configure GIT_CACHE_DIR to use an empty location."
                )
            _run_git_at(cache, "init", "--bare", str(repo))
            _run_git_at(repo, "remote", "add", "origin", url)
        else:
            is_bare = _run_git_at(repo, "rev-parse", "--is-bare-repository").strip()
            if is_bare != "true":
                raise ValueError(
                    f"Remote cache path is not a bare Git repository: {repo}. "
                    "Move the existing folder or configure GIT_CACHE_DIR to use an empty location."
                )
            configured_url = _run_git_at(repo, "remote", "get-url", "origin").strip()
            if configured_url != url:
                raise ValueError("The cached remote repository URL differs from GIT_REMOTE_URL. Remove the git-cache/github-remote.git folder before changing repositories.")
    else:
        _run_git_at(cache, "init", "--bare", str(repo))
        _run_git_at(repo, "remote", "add", "origin", url)
    if branches is None:
        refspecs = ["+refs/heads/*:refs/remotes/origin/*"]
        fetch_args = ["fetch", "--prune", "origin", *refspecs]
    else:
        refspecs = [
            f"+refs/heads/{branch}:refs/remotes/origin/{branch}"
            for branch in dict.fromkeys(branches)
        ]
        fetch_args = ["fetch", "origin", *refspecs]
    logger.info("REMOTE FETCH START | scope=%s", "all branches" if branches is None else ",".join(branches))
    fetch_started = time.perf_counter()
    try:
        _run_git_at(repo, *fetch_args, timeout=120)
    except Exception:
        logger.exception("REMOTE FETCH FAILED | elapsed=%.2fs", time.perf_counter() - fetch_started)
        raise
    logger.info("REMOTE FETCH COMPLETE | elapsed=%.2fs", time.perf_counter() - fetch_started)
    logger.info("REMOTE FETCH HEAD CHECK START")
    head_exists = _remote_head_exists(repo)
    head = _run_git_at(repo, "rev-parse", "--verify", "refs/remotes/origin/HEAD", timeout=10).strip() if head_exists else ""
    logger.info("REMOTE FETCH READY | default_head=%s", bool(head))
    return {"repository_url": url, "git_dir": str(repo), "remote_head": head}


def _remote_head_exists(repo: Path) -> bool:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    try:
        result = subprocess.run(
            ["git", "--git-dir", str(repo), "rev-parse", "--verify", "refs/remotes/origin/HEAD"],
            cwd=str(repo), stdin=subprocess.DEVNULL, capture_output=True, text=True,
            timeout=10, env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError("Git remote default-branch lookup timed out after 10 seconds.") from exc
    return result.returncode == 0


def _remote_branch_ref(branch: str) -> str:
    branch = _validate_ref(branch, "branch")
    repo = _remote_repo_dir()
    _run_git_at(repo, "check-ref-format", "--branch", branch)
    ref = f"refs/remotes/origin/{branch}"
    _run_git_at(repo, "rev-parse", "--verify", f"{ref}^{{commit}}")
    return ref


def _blob_metadata(repo: Path, ref: str, path: str) -> dict[str, Any] | None:
    result = subprocess.run(
        ["git", "--git-dir", str(repo), "rev-parse", "--verify", f"{ref}:{path}"],
        cwd=str(repo), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
    )
    if result.returncode:
        return None
    sha = result.stdout.strip()
    size = int(_run_git_at(repo, "cat-file", "-s", sha))
    return {"sha": sha, "size_bytes": size}


def _line_count(repo: Path, ref: str, path: str) -> int | None:
    result = subprocess.run(
        ["git", "--git-dir", str(repo), "show", f"{ref}:{path}"],
        cwd=str(repo), stdin=subprocess.DEVNULL, capture_output=True, timeout=30,
    )
    if result.returncode:
        return None
    return len(result.stdout.splitlines())


def _parse_hunks(patch: str) -> list[dict[str, Any]]:
    hunks: list[dict[str, Any]] = []
    current = None
    old_line = new_line = 0
    header_re = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)")
    for line in patch.splitlines():
        match = header_re.match(line)
        if match:
            if current is not None:
                hunks.append(current)
            old_line, new_line = int(match.group(1)), int(match.group(3))
            current = {"header": line, "old_start": old_line, "new_start": new_line, "lines": []}
            continue
        if current is None:
            continue
        if line.startswith("\\ No newline"):
            current["lines"].append({"type": "meta", "text": line})
        elif line.startswith("+") and not line.startswith("+++"):
            current["lines"].append({"type": "added", "old_line": None, "new_line": new_line, "text": line[1:]})
            new_line += 1
        elif line.startswith("-") and not line.startswith("---"):
            current["lines"].append({"type": "removed", "old_line": old_line, "new_line": None, "text": line[1:]})
            old_line += 1
        elif line.startswith(" "):
            current["lines"].append({"type": "context", "old_line": old_line, "new_line": new_line, "text": line[1:]})
            old_line += 1
            new_line += 1
    if current is not None:
        hunks.append(current)
    return hunks


def _file_diff(repo: Path, source_ref: str, target_ref: str, status: str, path: str,
               include_diff: bool = True) -> dict[str, Any]:
    # Diff order is target -> source: additions are code present in source branch.
    old_meta = _blob_metadata(repo, target_ref, path)
    new_meta = _blob_metadata(repo, source_ref, path)
    suffix = Path(path).suffix.lower()
    binary_extensions = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".pdf", ".zip", ".gz", ".7z", ".exe", ".dll", ".so", ".dylib", ".mp3", ".mp4", ".wav", ".woff", ".woff2", ".ttf", ".otf"}
    is_binary = suffix in binary_extensions
    item: dict[str, Any] = {
        "path": path,
        "change_type": {"A": "added", "D": "deleted", "M": "modified", "T": "type_changed"}.get(status, status),
        "status_code": status,
        "binary": is_binary,
        "extension": suffix,
        "source": {**(new_meta or {}), "line_count": None if is_binary else _line_count(repo, source_ref, path)},
        "target": {**(old_meta or {}), "line_count": None if is_binary else _line_count(repo, target_ref, path)},
        "additions": 0,
        "deletions": 0,
    }
    if is_binary:
        item.update({"diff": None, "hunks": [], "diff_truncated": False,
                     "diff_note": "Binary file; code diff is not applicable."})
        return item
    if ((old_meta and old_meta["size_bytes"] > MAX_FILE_BYTES)
            or (new_meta and new_meta["size_bytes"] > MAX_FILE_BYTES)):
        item.update({"diff": None, "hunks": [], "diff_truncated": True,
                     "diff_note": f"File exceeds the {MAX_FILE_BYTES} byte per-file diff limit."})
        return item
    if not include_diff:
        item.update({"diff": None, "hunks": [], "diff_truncated": True,
                     "diff_note": f"Overall diff payload limit of {MAX_TOTAL_DIFF_BYTES} bytes reached; file metadata is still included."})
        return item
    patch = _run_git_at(repo, "diff", "--no-ext-diff", "--no-color", "--no-renames", "--unified=3",
                        target_ref, source_ref, "--", path, timeout=60)
    if "Binary files " in patch or "GIT binary patch" in patch:
        item.update({"binary": True, "source": {**(new_meta or {}), "line_count": None},
                     "target": {**(old_meta or {}), "line_count": None},
                     "diff": None, "hunks": [], "diff_truncated": False,
                     "diff_note": "Git identifies this file as binary; code diff is not applicable."})
        return item
    patch_size = len(patch.encode("utf-8"))
    if patch_size > MAX_FILE_BYTES:
        item.update({"diff": None, "hunks": [], "diff_truncated": True,
                     "diff_note": f"Generated diff exceeds the {MAX_FILE_BYTES} byte per-file diff payload limit."})
        return item
    hunks = _parse_hunks(patch)
    item["hunks"] = hunks
    item["diff"] = patch
    item["diff_truncated"] = False
    item["additions"] = sum(1 for h in hunks for line in h["lines"] if line["type"] == "added")
    item["deletions"] = sum(1 for h in hunks for line in h["lines"] if line["type"] == "removed")
    item["diff_size_bytes"] = patch_size
    return item


@mcp.tool()
def get_repository_status() -> dict[str, Any]:
    """Return the current local Git branch, HEAD commit, and working-tree status (read-only)."""
    try:
        branch = _run_git("branch", "--show-current")
        commit = _run_git("rev-parse", "--short", "HEAD")
        status = _run_git("status", "--short", "--branch")
        return {"repository": str(repository_root()), "branch": branch or "(detached HEAD)",
                "head": commit, "working_tree": status,
                "has_changes": any(line and not line.startswith("##") for line in status.splitlines())}
    except Exception as exc:
        return {"error": str(exc), "repository": str(repository_root())}


@mcp.tool()
def get_latest_commit() -> dict[str, Any]:
    """Return the actual latest commit metadata from the configured local repository."""
    try:
        fields = _run_git(
            "log", "-1", "--format=%H%x00%h%x00%aI%x00%an%x00%s"
        ).split("\0")
        if len(fields) != 5 or not all(fields):
            raise RuntimeError("Git returned incomplete latest-commit metadata.")
        return {
            "repository": str(repository_root()),
            "commit": fields[0],
            "short_commit": fields[1],
            "date": fields[2],
            "author": fields[3],
            "subject": fields[4],
        }
    except Exception as exc:
        return {"error": str(exc), "repository": str(repository_root())}


@mcp.tool()
def list_uncommitted_files() -> dict[str, Any]:
    """List actual staged, unstaged, and untracked files from the local Git working tree."""
    try:
        output = _run_git_at(
            repository_root(), "status", "--porcelain=v1", "-z",
            "--untracked-files=all",
        )
        entries = output.split("\0")
        files = []
        index = 0
        while index < len(entries):
            entry = entries[index]
            index += 1
            if not entry:
                continue
            if len(entry) < 4 or entry[2] != " ":
                raise RuntimeError("Git returned an invalid porcelain status entry.")
            status = entry[:2]
            path = entry[3:]
            if not path:
                raise RuntimeError("Git returned a status entry without a file path.")
            item = {
                "path": path,
                "status": status,
                "staged": status[0] not in (" ", "?"),
                "unstaged": status[1] not in (" ", "?"),
                "untracked": status == "??",
            }
            if "R" in status or "C" in status:
                if index >= len(entries) or not entries[index]:
                    raise RuntimeError("Git returned an incomplete rename/copy status entry.")
                item["original_path"] = entries[index]
                index += 1
            files.append(item)
        return {"repository": str(repository_root()), "files": files, "count": len(files)}
    except Exception as exc:
        return {"error": str(exc), "repository": str(repository_root())}


@mcp.tool()
def search_code(query: str, max_results: int = 12) -> dict[str, Any]:
    """Search tracked source files in the configured local repository."""
    query = (query or "").strip()
    if len(query) < 2:
        return {"error": "Search query must contain at least two characters."}
    max_results = max(1, min(int(max_results), 30))
    try:
        output = _run_git("grep", "-n", "-I", "-F", "-e", query, "--", ".", timeout=25)
        matches = []
        for line in output.splitlines():
            parts = line.split(":", 2)
            if len(parts) == 3:
                matches.append({"file": parts[0], "line": int(parts[1]), "text": parts[2][:500]})
                if len(matches) >= max_results:
                    break
        return {"query": query, "matches": matches, "truncated": len(matches) >= max_results}
    except RuntimeError as exc:
        if "status 1" in str(exc).lower():
            return {"query": query, "matches": [], "truncated": False}
        return {"error": str(exc), "query": query}
    except Exception as exc:
        return {"error": str(exc), "query": query}


@mcp.tool()
def read_repository_file(path: str, start_line: int = 1, max_lines: int = 160) -> dict[str, Any]:
    """Read a text file from the configured local repository."""
    try:
        target = _safe_repo_path(path)
        if not target.exists():
            return {"error": f"File not found: {path}"}
        if target.stat().st_size > MAX_FILE_BYTES:
            return {"error": "File is larger than the 2 MB read limit."}
        lines = target.read_text(encoding="utf-8").splitlines()
        start, count = max(1, int(start_line)), max(1, min(int(max_lines), 300))
        selected = lines[start - 1:start - 1 + count]
        return {"path": path, "start_line": start,
                "end_line": start + len(selected) - 1 if selected else start - 1,
                "total_lines": len(lines),
                "content": "\n".join(f"{start + i}: {line}" for i, line in enumerate(selected)),
                "truncated": start - 1 + count < len(lines)}
    except UnicodeDecodeError:
        return {"error": "The requested file is not valid UTF-8 text."}
    except Exception as exc:
        return {"error": str(exc)}


@mcp.tool()
def get_file_history(path: str, limit: int = 8) -> dict[str, Any]:
    """Return recent Git commits that changed a local repository file."""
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
    """Compare two refs in the configured local repository (summary only)."""
    try:
        base_ref, head_ref = _validate_ref(base, "base"), _validate_ref(head, "head")
        _run_git("rev-parse", "--verify", f"{base_ref}^{{commit}}")
        _run_git("rev-parse", "--verify", f"{head_ref}^{{commit}}")
        stat = _run_git("diff", "--stat", "--no-ext-diff", f"{base_ref}...{head_ref}", "--")
        names = _run_git("diff", "--name-status", "--no-ext-diff", f"{base_ref}...{head_ref}", "--")
        files = [{"change": p[0], "file": p[1]} for line in names.splitlines() if len(p := line.split("\t", 1)) == 2]
        return {"base": base_ref, "head": head_ref, "files": files, "stat": stat}
    except Exception as exc:
        return {"error": str(exc), "base": base, "head": head}


@mcp.tool()
def fetch_remote_repository() -> dict[str, Any]:
    """Clone/fetch the single GitHub repository configured by GIT_REMOTE_URL."""
    try:
        result = _ensure_remote_fetched()
        branches = _run_git_at(_remote_repo_dir(), "for-each-ref", "--format=%(refname:strip=3)", "refs/remotes/origin")
        return {**result, "branches": sorted(x for x in branches.splitlines() if x and x != "HEAD")}
    except Exception as exc:
        return {"error": str(exc)}


@mcp.tool()
def list_remote_branches() -> dict[str, Any]:
    """List remote branch names without cloning or downloading repository history."""
    try:
        url = _remote_url()
        output = _run_git_at(
            SERVER_DIR, "ls-remote", "--heads", url, timeout=30
        )
        branches = []
        for line in output.splitlines():
            fields = line.split("\t", 1)
            if len(fields) == 2 and fields[1].startswith("refs/heads/"):
                branches.append(fields[1][len("refs/heads/"):])
        return {"repository_url": url, "branches": sorted(branches)}
    except Exception as exc:
        return {"error": str(exc)}


@mcp.tool()
def compare_remote_branches(source_branch: str, target_branch: str) -> dict[str, Any]:
    """Fetch GitHub and return source-only commits plus complete file diffs (source A vs target B).

    Additions are lines present in source_branch but absent from target_branch. The result
    includes old/new line numbers, per-file blob metadata, and binary-file metadata.
    """
    started = time.perf_counter()
    phase = "validate branches"
    try:
        logger.info("REMOTE COMPARE START | source=%s target=%s", source_branch, target_branch)
        source_branch = _validate_ref(source_branch, "source branch")
        target_branch = _validate_ref(target_branch, "target branch")
        _run_git_at(SERVER_DIR, "check-ref-format", "--branch", source_branch)
        _run_git_at(SERVER_DIR, "check-ref-format", "--branch", target_branch)
        phase = "fetch selected branches"
        fetched = _ensure_remote_fetched([source_branch, target_branch])
        repo = _remote_repo_dir()
        phase = "resolve branch refs"
        source_ref = _remote_branch_ref(source_branch)
        target_ref = _remote_branch_ref(target_branch)
        logger.info("REMOTE COMPARE REFS RESOLVED")
        source_sha = _run_git_at(repo, "rev-parse", source_ref).strip()
        target_sha = _run_git_at(repo, "rev-parse", target_ref).strip()
        phase = "calculate commit history"
        merge_base = _run_git_at(repo, "merge-base", target_ref, source_ref).strip()
        counts = _run_git_at(repo, "rev-list", "--left-right", "--count", f"{target_ref}...{source_ref}").split()
        behind, ahead = (int(counts[0]), int(counts[1]))
        log = _run_git_at(repo, "log", "--right-only", "--cherry-pick",
                          "--format=%H%x09%an%x09%aI%x09%s", f"{target_ref}...{source_ref}")
        logger.info("REMOTE COMPARE HISTORY COMPLETE | source_only_commits=%d", len(log.splitlines()))
        commits = []
        for line in log.splitlines():
            parts = line.split("\t", 3)
            if len(parts) == 4:
                commits.append({"sha": parts[0], "author": parts[1], "date": parts[2], "message": parts[3]})
        phase = "enumerate changed files"
        names = _run_git_at(repo, "diff", "--name-status", "-z", "--no-renames", target_ref, source_ref)
        fields = names.split("\0")
        file_pairs = []
        index = 0
        while index + 1 < len(fields):
            status = fields[index]
            path = fields[index + 1]
            index += 2
            if status and path:
                file_pairs.append((status[0], path))
        logger.info("REMOTE COMPARE FILES | count=%d", len(file_pairs))
        files = []
        total_bytes = 0
        phase = "build file diffs"
        for index, (status, path) in enumerate(file_pairs, start=1):
            file_started = time.perf_counter()
            logger.info("REMOTE DIFF FILE START | index=%d total=%d status=%s", index, len(file_pairs), status)
            include_diff = total_bytes < MAX_TOTAL_DIFF_BYTES
            item = _file_diff(repo, source_ref, target_ref, status, path, include_diff=include_diff)
            patch_bytes = int(item.get("diff_size_bytes", 0))
            if total_bytes + patch_bytes > MAX_TOTAL_DIFF_BYTES:
                item.update({"diff": None, "hunks": [], "diff_truncated": True,
                             "diff_note": f"Total comparison payload limit of {MAX_TOTAL_DIFF_BYTES} bytes reached. Re-run with a narrower branch/file scope."})
                item["additions"] = 0
                item["deletions"] = 0
            else:
                total_bytes += patch_bytes
            files.append(item)
            logger.info("REMOTE DIFF FILE COMPLETE | index=%d total=%d elapsed=%.2fs truncated=%s",
                        index, len(file_pairs), time.perf_counter() - file_started,
                        item.get("diff_truncated", False))
        logger.info("REMOTE COMPARE COMPLETE | source=%s target=%s files=%d elapsed=%.2fs",
                    source_branch, target_branch, len(files), time.perf_counter() - started)
        return {
            "repository_url": fetched["repository_url"],
            "source_branch": source_branch, "target_branch": target_branch,
            "source_commit": source_sha, "target_commit": target_sha,
            "merge_base": merge_base, "target_only_commit_count": behind,
            "source_only_commit_count": len(commits),
            "source_ahead_commit_count": ahead,
            "target_ahead_commit_count": behind,
            "source_only_commits": commits,
            "changed_file_count": len(files),
            "additions": sum(f["additions"] for f in files),
            "deletions": sum(f["deletions"] for f in files),
            "files": files, "diff_payload_bytes": total_bytes,
            "complete": all(not f.get("diff_truncated") for f in files),
            "comparison_direction": "target -> source; added lines exist in source and are absent from target",
        }
    except Exception as exc:
        logger.exception("REMOTE COMPARE FAILED | source=%s target=%s phase=%s elapsed=%.2fs",
                         source_branch, target_branch, phase, time.perf_counter() - started)
        return {"error": str(exc), "source_branch": source_branch, "target_branch": target_branch}


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stderr,
        force=True,
    )
    mcp.run(transport="stdio")
