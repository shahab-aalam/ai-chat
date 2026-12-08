"""Persisted, explicitly confirmed GitHub pull-request workflow."""
from __future__ import annotations

import logging
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from . import database
from .mcp_servers import repository_server

logger = logging.getLogger(__name__)
CommandRunner = Callable[..., subprocess.CompletedProcess]
MAX_PR_PREVIEW_DIFF_BYTES = 1_000_000


def new_workflow(session_id: str, comparison: dict[str, Any]) -> dict[str, Any]:
    if comparison.get("error"):
        raise ValueError(f"Branch comparison failed: {comparison['error']}")
    required = ("repository_url", "source_branch", "target_branch", "source_commit", "target_commit")
    if any(not isinstance(comparison.get(key), str) or not comparison[key] for key in required):
        raise ValueError("Branch comparison is missing repository or commit information.")
    if comparison["source_branch"] == comparison["target_branch"]:
        raise ValueError("Choose different source and target branches.")
    if not isinstance(comparison.get("files"), list) or not comparison["files"]:
        raise ValueError("There are no changed files to include in a pull request.")
    workflow_id = database.new_id()
    workflow = {
        "id": workflow_id,
        "session_id": session_id,
        "status": "selecting",
        "comparison": comparison,
        "selection": {"files": [], "hunks": {}},
        "title": f"Changes from {comparison['source_branch']} to {comparison['target_branch']}",
        "body": "",
        "draft": False,
        "preview": None,
        "pr_url": None,
        "head_branch": None,
        "error": None,
    }
    database.create_pr_workflow(workflow)
    return workflow


def _selection_patch(
    comparison: dict[str, Any], selection: dict[str, Any]
) -> tuple[str, list[str]]:
    files = comparison.get("files")
    if not isinstance(files, list):
        raise ValueError("The saved comparison has no file list.")
    selected_files = selection.get("files", [])
    selected_hunks = selection.get("hunks", {})
    if not isinstance(selected_files, list) or not isinstance(selected_hunks, dict):
        raise ValueError("Change selection has an invalid shape.")
    if any(not isinstance(path, str) for path in selected_files):
        raise ValueError("Selected file paths must be strings.")
    if len(set(selected_files)) != len(selected_files):
        raise ValueError("A file may only be selected once.")

    by_path = {item.get("path"): item for item in files if isinstance(item, dict)}
    unknown_paths = (set(selected_files) | set(selected_hunks)) - set(by_path)
    if unknown_paths:
        raise ValueError("Selection contains a file that is not in this branch comparison.")

    patch_parts: list[str] = []
    selected_paths: list[str] = []
    for path in selected_files:
        if path in selected_hunks:
            raise ValueError(f"Choose either the entire file or individual changes for {path}.")
        item = by_path[path]
        patch = item.get("diff")
        if item.get("binary") or item.get("diff_truncated") or not isinstance(patch, str) or not patch:
            raise ValueError(f"{path} has no complete text diff and cannot be selected.")
        patch_parts.append(patch)
        selected_paths.append(path)

    for path, indexes in selected_hunks.items():
        item = by_path[path]
        if item.get("binary") or item.get("diff_truncated"):
            raise ValueError(f"{path} has no complete text diff and cannot be selected.")
        hunks = item.get("hunks")
        patch = item.get("diff")
        if not isinstance(hunks, list) or not isinstance(patch, str) or not patch:
            raise ValueError(f"{path} does not contain selectable diff hunks.")
        if item.get("change_type") != "modified":
            raise ValueError(f"Select the entire {item.get('change_type', 'changed')} file {path}; its hunks cannot be applied independently.")
        if not isinstance(indexes, list) or not indexes:
            raise ValueError(f"Select at least one change hunk in {path}.")
        if any(not isinstance(index, int) or isinstance(index, bool) for index in indexes):
            raise ValueError(f"Hunk indexes for {path} must be integers.")
        if len(set(indexes)) != len(indexes) or any(index < 0 or index >= len(hunks) for index in indexes):
            raise ValueError(f"Selection contains an invalid hunk for {path}.")

        patch_lines = patch.splitlines(keepends=True)
        hunk_starts = [i for i, line in enumerate(patch_lines) if line.startswith("@@ ")]
        if len(hunk_starts) != len(hunks):
            raise ValueError(f"The saved diff for {path} is inconsistent; compare the branches again.")
        prefix = patch_lines[:hunk_starts[0]]
        chosen = []
        for position, start in enumerate(hunk_starts):
            end = hunk_starts[position + 1] if position + 1 < len(hunk_starts) else len(patch_lines)
            if position in indexes:
                chosen.extend(patch_lines[start:end])
        patch_parts.append("".join(prefix + chosen))
        selected_paths.append(path)

    if not patch_parts:
        raise ValueError("Select at least one file or change hunk.")
    return "".join(patch_parts), selected_paths


def _run(
    command: list[str],
    cwd: Path | None = None,
    *,
    input_text: str | None = None,
    timeout: int = 60,
    runner: CommandRunner = subprocess.run,
) -> str:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    try:
        options: dict[str, Any] = {
            "cwd": str(cwd) if cwd else None,
            "capture_output": True,
            "timeout": timeout,
            "check": False,
            "env": env,
        }
        if input_text is None:
            options["stdin"] = subprocess.DEVNULL
            options.update({"text": True, "encoding": "utf-8", "errors": "replace"})
            result = runner(command, **options)
        else:
            result = runner(command, input=input_text.encode("utf-8"), **options)
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"Command timed out after {timeout} seconds: {command[0]}") from exc
    except FileNotFoundError as exc:
        raise RuntimeError(f"Required command '{command[0]}' was not found. Install Git and GitHub CLI (gh).") from exc
    if result.returncode:
        stderr = result.stderr.decode("utf-8", errors="replace") if isinstance(result.stderr, bytes) else result.stderr
        stdout = result.stdout.decode("utf-8", errors="replace") if isinstance(result.stdout, bytes) else result.stdout
        detail = (stderr or stdout or "no details").strip()
        raise RuntimeError(f"{command[0]} command failed: {detail}")
    output = result.stdout.decode("utf-8", errors="replace") if isinstance(result.stdout, bytes) else result.stdout
    return output.strip()


def _verify_branch_snapshot(workflow: dict[str, Any]) -> tuple[Path, str, str]:
    comparison = workflow["comparison"]
    configured_url = repository_server._remote_url()
    if configured_url != comparison["repository_url"]:
        raise ValueError(
            "The configured GitHub repository changed after comparison. Compare the branches again."
        )
    fetched = repository_server._ensure_remote_fetched(
        [comparison["source_branch"], comparison["target_branch"]]
    )
    repo = Path(fetched["git_dir"])
    source_ref = repository_server._remote_branch_ref(comparison["source_branch"])
    target_ref = repository_server._remote_branch_ref(comparison["target_branch"])
    source_sha = repository_server._run_git_at(repo, "rev-parse", source_ref).strip()
    target_sha = repository_server._run_git_at(repo, "rev-parse", target_ref).strip()
    if source_sha != comparison["source_commit"] or target_sha != comparison["target_commit"]:
        raise ValueError(
            "A branch changed after comparison. Compare the branches again before preparing this pull request."
        )
    return repo, source_sha, target_sha


def _apply_selected_changes(
    workflow: dict[str, Any],
    selection: dict[str, Any],
    *,
    publish: bool,
    runner: CommandRunner = subprocess.run,
) -> dict[str, Any]:
    comparison = workflow["comparison"]
    patch, paths = _selection_patch(comparison, selection)
    if publish:
        _github_slug(comparison["repository_url"])
    remote_repo, source_sha, target_sha = _verify_branch_snapshot(workflow)
    branch = f"ai-chat/pr-{workflow['id'][:12]}"

    with tempfile.TemporaryDirectory(prefix="ai-chat-pr-") as temp_dir:
        worktree = Path(temp_dir) / "repository"
        _run(["git", "clone", "--shared", "--no-checkout", str(remote_repo), str(worktree)], runner=runner)
        _run(["git", "config", "core.autocrlf", "false"], cwd=worktree, runner=runner)
        _run(["git", "checkout", "--detach", target_sha], cwd=worktree, runner=runner)
        if publish:
            _run(["git", "checkout", "-b", branch], cwd=worktree, runner=runner)
            _run(["git", "config", "user.name", "Repository PR Assistant"], cwd=worktree, runner=runner)
            _run(["git", "config", "user.email", "repository-pr-assistant@users.noreply.github.com"], cwd=worktree, runner=runner)

        _run(["git", "apply", "--check", "--index", "-"], cwd=worktree,
             input_text=patch, runner=runner)
        _run(["git", "apply", "--index", "-"], cwd=worktree,
             input_text=patch, runner=runner)
        numstat = _run(["git", "diff", "--cached", "--numstat"], cwd=worktree, runner=runner)
        if not numstat:
            raise ValueError("The selected changes do not produce any changes against the target branch.")
        additions = deletions = 0
        applied_paths = []
        for line in numstat.splitlines():
            added, removed, path = line.split("\t", 2)
            if added != "-" and removed != "-":
                additions += int(added)
                deletions += int(removed)
            applied_paths.append(path)
        selected_diff = _run(
            ["git", "diff", "--cached", "--no-ext-diff", "--no-color"],
            cwd=worktree,
            runner=runner,
        )
        diff_size = len(selected_diff.encode("utf-8"))
        preview = {
            "files": applied_paths,
            "selected_files": paths,
            "additions": additions,
            "deletions": deletions,
            "stat": _run(["git", "diff", "--cached", "--stat"], cwd=worktree, runner=runner),
            "diff": selected_diff if diff_size <= MAX_PR_PREVIEW_DIFF_BYTES else None,
            "diff_truncated": diff_size > MAX_PR_PREVIEW_DIFF_BYTES,
            "source_commit": source_sha,
            "target_commit": target_sha,
        }
        if preview["diff_truncated"]:
            preview["diff_note"] = (
                f"The selected patch is larger than {MAX_PR_PREVIEW_DIFF_BYTES} bytes. "
                "Review individual selections in the comparison above."
            )
        if not publish:
            return preview

        title = workflow.get("title", "").strip()
        if not title or len(title) > 256:
            raise ValueError("Pull request title must contain 1 to 256 characters.")
        body = workflow.get("body", "")
        if not isinstance(body, str) or len(body) > 20_000:
            raise ValueError("Pull request description must be no more than 20,000 characters.")
        _run(
            ["git", "remote", "set-url", "origin", comparison["repository_url"]],
            cwd=worktree,
            runner=runner,
        )
        _run(["git", "commit", "-m", title], cwd=worktree, timeout=120, runner=runner)
        commit_sha = _run(["git", "rev-parse", "HEAD"], cwd=worktree, runner=runner)
        _verify_branch_snapshot(workflow)

        existing = runner(
            ["git", "ls-remote", "origin", f"refs/heads/{branch}"],
            cwd=str(worktree), stdin=subprocess.DEVNULL, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=60, check=False,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"},
        )
        if existing.returncode:
            raise RuntimeError(f"Unable to check the pull request branch on GitHub: {(existing.stderr or '').strip()}")
        if existing.stdout.strip():
            if existing.stdout.split()[0] != commit_sha:
                raise ValueError(f"Generated branch {branch} already exists with different content.")
        else:
            _run(["git", "push", "origin", f"HEAD:refs/heads/{branch}"],
                 cwd=worktree, timeout=120, runner=runner)

        repository_url = comparison["repository_url"]
        slug = _github_slug(repository_url)
        gh_args = [
            "gh", "pr", "create", "--repo", slug, "--head", branch,
            "--base", comparison["target_branch"], "--title", title, "--body", body,
        ]
        if workflow.get("draft"):
            gh_args.append("--draft")
        pr_url = _run(gh_args, cwd=worktree, timeout=120, runner=runner)
        if not pr_url.startswith("https://github.com/") or "/pull/" not in pr_url:
            raise RuntimeError("GitHub CLI did not return a valid pull request URL.")
        return {**preview, "head_branch": branch, "pr_url": pr_url, "commit_sha": commit_sha}


def _github_slug(repository_url: str) -> str:
    if repository_url.startswith("git@github.com:"):
        slug = repository_url[len("git@github.com:"):]
    else:
        parsed = urlparse(repository_url)
        if parsed.scheme != "https" or parsed.hostname != "github.com" or parsed.username or parsed.password:
            raise ValueError("Pull request publishing is only supported for the configured GitHub repository.")
        slug = parsed.path.lstrip("/")
    slug = slug.removesuffix(".git")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", slug):
        raise ValueError("Configured repository URL is not a valid GitHub owner/repository.")
    return slug


def preview_workflow(
    session_id: str, workflow_id: str, payload: dict[str, Any]
) -> dict[str, Any]:
    workflow = database.get_pr_workflow(session_id, workflow_id)
    if not workflow:
        raise ValueError("Pull request workflow was not found.")
    if workflow["status"] not in {"selecting", "preview_ready"}:
        raise ValueError(f"Cannot preview a pull request in state '{workflow['status']}'.")
    title = payload.get("title")
    body = payload.get("body", "")
    draft = payload.get("draft", False)
    if not isinstance(title, str) or not title.strip() or len(title.strip()) > 256:
        raise ValueError("Pull request title must contain 1 to 256 characters.")
    if not isinstance(body, str) or len(body) > 20_000:
        raise ValueError("Pull request description must be no more than 20,000 characters.")
    if not isinstance(draft, bool):
        raise ValueError("Draft setting must be true or false.")
    selection = payload.get("selection")
    if not isinstance(selection, dict):
        raise ValueError("A file and hunk selection is required.")
    preview = _apply_selected_changes(workflow, selection, publish=False)
    workflow.update({
        "status": "preview_ready",
        "selection": selection,
        "title": title.strip(),
        "body": body,
        "draft": draft,
        "preview": preview,
        "error": None,
    })
    database.update_pr_workflow(workflow)
    return workflow


def save_selection(
    session_id: str, workflow_id: str, payload: dict[str, Any]
) -> dict[str, Any]:
    workflow = database.get_pr_workflow(session_id, workflow_id)
    if not workflow:
        raise ValueError("Pull request workflow was not found.")
    if workflow["status"] not in {"selecting", "preview_ready"}:
        raise ValueError(f"Cannot change selection in state '{workflow['status']}'.")
    selection = payload.get("selection")
    if not isinstance(selection, dict):
        raise ValueError("A file and hunk selection is required.")
    if selection.get("files") or selection.get("hunks"):
        _selection_patch(workflow["comparison"], selection)
    title = payload.get("title", workflow["title"])
    body = payload.get("body", workflow["body"])
    draft = payload.get("draft", workflow["draft"])
    if not isinstance(title, str) or len(title.strip()) > 256:
        raise ValueError("Pull request title must be no more than 256 characters.")
    if not isinstance(body, str) or len(body) > 20_000:
        raise ValueError("Pull request description must be no more than 20,000 characters.")
    if not isinstance(draft, bool):
        raise ValueError("Draft setting must be true or false.")
    workflow.update({
        "status": "selecting",
        "selection": selection,
        "title": title.strip(),
        "body": body,
        "draft": draft,
        "preview": None,
        "error": None,
    })
    database.update_pr_workflow(workflow)
    return workflow


def create_pull_request(
    session_id: str,
    workflow_id: str,
    *,
    confirmed: bool,
    runner: CommandRunner = subprocess.run,
) -> dict[str, Any]:
    if confirmed is not True:
        raise ValueError("Explicit confirmation is required before publishing a pull request.")
    workflow = database.get_pr_workflow(session_id, workflow_id)
    if not workflow:
        raise ValueError("Pull request workflow was not found.")
    if workflow["status"] != "preview_ready" or not workflow.get("preview"):
        raise ValueError("Review and preview the selected changes before creating the pull request.")
    if not workflow.get("title", "").strip():
        raise ValueError("Pull request title is required.")
    workflow["status"] = "creating"
    workflow["error"] = None
    database.update_pr_workflow(workflow)
    try:
        result = _apply_selected_changes(
            workflow, workflow["selection"], publish=True, runner=runner
        )
    except Exception as exc:
        workflow["status"] = "failed"
        workflow["error"] = str(exc)
        workflow["head_branch"] = f"ai-chat/pr-{workflow_id[:12]}"
        database.update_pr_workflow(workflow)
        logger.exception("PULL REQUEST CREATE FAILED | workflow=%s", workflow_id)
        raise
    workflow.update({
        "status": "created",
        "head_branch": result["head_branch"],
        "pr_url": result["pr_url"],
        "preview": {key: value for key, value in result.items() if key != "pr_url"},
        "error": None,
    })
    database.update_pr_workflow(workflow)
    logger.info("PULL REQUEST CREATED | workflow=%s branch=%s url=%s",
                workflow_id, workflow["head_branch"], workflow["pr_url"])
    return workflow


def cancel_workflow(session_id: str, workflow_id: str) -> dict[str, Any]:
    workflow = database.get_pr_workflow(session_id, workflow_id)
    if not workflow:
        raise ValueError("Pull request workflow was not found.")
    if workflow["status"] in {"creating", "created"}:
        raise ValueError(f"Cannot cancel a pull request in state '{workflow['status']}'.")
    workflow["status"] = "cancelled"
    workflow["preview"] = None
    database.update_pr_workflow(workflow)
    return workflow
