import asyncio
import importlib.util
import json
import os
import subprocess
import tempfile
from pathlib import Path



def numeric_result(value):
    if isinstance(value, dict):
        for key in ("result", "value", "output"):
            if key in value:
                return numeric_result(value[key])
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            if parsed != value:
                return numeric_result(parsed)
        except (json.JSONDecodeError, TypeError):
            pass
        return float(value.strip())
    raise AssertionError(f"Cannot interpret MCP calculator result: {value!r}")


def make_git_repo(root: Path):
    def git(*args):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)
    git("init", "-b", "main")
    git("config", "user.email", "mcp-test@example.invalid")
    git("config", "user.name", "MCP Integration Test")
    (root / "auth.py").write_text("TOKEN_TTL = 1800\n", encoding="utf-8")
    git("add", "auth.py")
    git("commit", "-m", "Add auth implementation")


async def main():
    if importlib.util.find_spec("mcp") is None:
        raise RuntimeError("MCP SDK is not installed. Install backend requirements before running the stdio integration test.")
    from app.mcp_client import MCPToolGateway
    with tempfile.TemporaryDirectory() as temp_dir:
        repo_root = Path(temp_dir)
        make_git_repo(repo_root)
        previous = os.environ.get("GIT_REPOSITORY_ROOT")
        os.environ["GIT_REPOSITORY_ROOT"] = str(repo_root)
        try:
            async with MCPToolGateway({"calculator", "countries", "repository"}) as gateway:
                tools = await gateway.list_ollama_tools({"calculator", "countries", "repository"})
                names = {item["function"]["name"] for item in tools}
                expected = {
                    "calculator__add_numbers", "calculator__subtract_numbers",
                    "calculator__multiply_numbers", "calculator__divide_numbers",
                    "countries__country_information",
                    "repository__get_repository_status", "repository__search_code",
                    "repository__get_latest_commit",
                    "repository__list_uncommitted_files",
                    "repository__read_repository_file", "repository__get_file_history",
                    "repository__compare_branches",
                    "repository__fetch_remote_repository",
                    "repository__list_remote_branches",
                    "repository__compare_remote_branches",
                }
                missing = expected - names
                if missing:
                    raise AssertionError(f"Missing discovered MCP tools: {sorted(missing)}")

                add_result = await gateway.call("calculator__add_numbers", {"a": 2, "b": 3})
                multiply_result = await gateway.call("calculator__multiply_numbers", {"a": 12, "b": 5})
                if numeric_result(add_result) != 5 or numeric_result(multiply_result) != 60:
                    raise AssertionError("Calculator MCP returned an unexpected result")

                status = await gateway.call("repository__get_repository_status", {})
                if status.get("branch") != "main":
                    raise AssertionError(f"Unexpected repository status: {status}")
                latest_commit = await gateway.call("repository__get_latest_commit", {})
                if latest_commit.get("error") or len(latest_commit.get("commit", "")) != 40:
                    raise AssertionError(f"Unexpected latest-commit result: {latest_commit}")
                uncommitted = await gateway.call("repository__list_uncommitted_files", {})
                if uncommitted.get("error") or uncommitted.get("files") != []:
                    raise AssertionError(f"Unexpected uncommitted-file result: {uncommitted}")
                search = await gateway.call("repository__search_code", {"query": "TOKEN_TTL"})
                if not search.get("matches") or search["matches"][0]["file"] != "auth.py":
                    raise AssertionError(f"Unexpected repository search result: {search}")
                read = await gateway.call("repository__read_repository_file", {"path": "auth.py"})
                if "TOKEN_TTL = 1800" not in read.get("content", ""):
                    raise AssertionError(f"Unexpected file content: {read}")

                print("PASS: Calculator, Countries, and Repository MCP tools discovered over stdio")
                print("PASS: Calculator MCP tool execution")
                print("PASS: Repository status, code search, and file reading over MCP")
                print("NOTE: Countries tool discovery verified; live REST Countries lookup requires the user's API credential.")
        finally:
            if previous is None:
                os.environ.pop("GIT_REPOSITORY_ROOT", None)
            else:
                os.environ["GIT_REPOSITORY_ROOT"] = previous


if __name__ == "__main__":
    asyncio.run(main())
