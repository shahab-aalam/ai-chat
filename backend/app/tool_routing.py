"""Deterministic routing gate for optional MCP capabilities."""
from __future__ import annotations

import re


def select_tool_servers(question: str) -> set[str]:
    q = question.casefold().strip()
    selected: set[str] = set()

    # Calculator: explicit calculations or arithmetic expressions.
    math_terms = (
        "calculate", "compute", "multiply", "multiplied", "divide", "divided",
        "subtract", "minus", "plus", "add ", "sum of", "product of",
    )
    if re.search(r"\d\s*[+*/-]\s*\d", q) or (
        any(term in q for term in math_terms) and bool(re.search(r"\d", q))
    ):
        selected.add("calculator")

    # Countries: require a country-data intent, not merely a country mention.
    country_intents = (
        "capital of", "population of", "currency of", "flag of",
        "official language of", "country information", "country details",
        "country lookup", "country data", "alpha-2 code", "alpha-3 code",
    )
    if any(term in q for term in country_intents):
        selected.add("countries")

    # Repository intelligence is selected for cross-source traceability and explicit code/Git tasks.
    traceability_intents = (
        "requirements with code", "requirements against code", "requirement to code",
        "requirement-to-code", "documented requirements", "uploaded document with",
        "documentation with the code", "documentation against the code",
        "does the implementation satisfy", "does our implementation satisfy",
        "check implementation against", "validate the implementation against",
        "compare the specification with", "compare the spec with",
        "compare the api documentation with", "compare api documentation with",
        "which requirements are implemented", "which requirements are missing",
        "trace requirements", "traceability", "documentation drift",
        "documented behavior", "implementation match the document",
        "match the requirements", "compare my document with the repository",
        "compare the uploaded document with the repository",
    )
    explicit_git_intents = (
        "git status", "current branch", "branch am i on", "what branch",
        "compare remote", "compare remote branches",
        "branch a", "branch b", "not merged", "not yet merged", "missing from",
        "code differences", "complete diff", "full diff", "branch comparison", "compare branch", "branch differences",
        "latest commit", "latest commits", "recent commit", "recent commits",
        "current commit", "last commit", "most recent commit",
        "commit history", "file history", "search the code", "search code",
        "find in the repository", "read repository file", "compare branches",
        "changes between branches", "working tree changes", "modified files in git",
    )
    file_read_intent = re.search(
        r"\b(?:read|open|show|display|view)\b.*"
        r"\b[\w.-]+(?:[\\/][\w.-]+)*\.[a-z0-9]{1,12}\b",
        q,
    )
    branch_diff_intent = (
        "branch" in q
        and any(term in q for term in ("compare", "difference", "changes", "which code", "what code", "show"))
        and any(term in q for term in ("not yet", "not merged", "missing", "different", "absent", "not present", "not exist", "ahead", "behind"))
    )
    local_branch_compare_intent = (
        "local" in q
        and "branch" in q
        and any(term in q for term in ("compare", "comparison", "difference", "changed file"))
    )
    uncommitted_files_intent = (
        any(term in q for term in ("uncommitted", "not committed", "not yet committed"))
        and any(term in q for term in ("file", "change", "working tree", "working directory"))
    )
    traceability_intent = any(term in q for term in traceability_intents)
    gitlab_resource_intent = any(term in q for term in (
        "branch", "commit", "file", "repository", "repo", "merge request",
        "merge requests", "mr", "contents",
    ))
    remote_gitlab_intent = any(term in q for term in (
        "remote branch", "remote commit", "remote repository", "remote repo",
        "merge request", "merge requests",
    )) or ("gitlab" in q and (
        gitlab_resource_intent or bool(file_read_intent)
    ))
    remote_branch_comparison = (
        remote_gitlab_intent
        and "branch" in q
        and any(term in q for term in ("compare", "comparison", "difference", "changes", "diff"))
    )
    if remote_gitlab_intent and not remote_branch_comparison:
        selected.add("gitlab")
    if (
        traceability_intent
        or remote_branch_comparison
        or (
            not remote_gitlab_intent
            and (
                any(term in q for term in explicit_git_intents)
                or file_read_intent
                or branch_diff_intent
                or local_branch_compare_intent
                or uncommitted_files_intent
            )
        )
    ):
        selected.add("repository")

    # A general comparison is a cross-source request when the user explicitly names both docs and code/repo.
    mentions_docs = any(term in q for term in ("document", "documentation", "requirements", "specification", "api spec"))
    mentions_repo = any(term in q for term in ("repository", "repo", "source code", "codebase", "code", "implementation", "git"))
    asks_compare = any(term in q for term in ("compare", "match", "verify", "validate", "satisfy", "consistent"))
    if mentions_docs and mentions_repo and asks_compare:
        selected.add("repository")

    return selected
