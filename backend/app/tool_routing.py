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
        "git status", "current branch", "latest commits", "recent commits",
        "commit history", "file history", "search the code", "search code",
        "find in the repository", "read repository file", "compare branches",
        "changes between branches", "working tree changes", "modified files in git",
    )
    if any(term in q for term in traceability_intents + explicit_git_intents):
        selected.add("repository")

    # A general comparison is a cross-source request when the user explicitly names both docs and code/repo.
    mentions_docs = any(term in q for term in ("document", "documentation", "requirements", "specification", "api spec"))
    mentions_repo = any(term in q for term in ("repository", "repo", "source code", "codebase", "code", "implementation", "git"))
    asks_compare = any(term in q for term in ("compare", "match", "verify", "validate", "satisfy", "consistent"))
    if mentions_docs and mentions_repo and asks_compare:
        selected.add("repository")

    return selected
