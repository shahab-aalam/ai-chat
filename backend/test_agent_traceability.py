import asyncio
import unittest
import sys
import types
from test_support import install_mcp_import_stub
install_mcp_import_stub()
# Stub only the RAG module import: this test verifies agent orchestration, not ChromaDB.
rag_stub = types.ModuleType("app.rag")
async def _unused_retrieve(*args, **kwargs):
    return []
rag_stub.retrieve = _unused_retrieve
sys.modules.setdefault("app.rag", rag_stub)
from unittest.mock import AsyncMock, patch

from app import agent


class FakeGateway:
    instances = []

    def __init__(self, servers):
        self.servers = set(servers)
        self.tool_routes = {}
        self.__class__.instances.append(self)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def list_ollama_tools(self, servers=None):
        return [{"type": "function", "function": {"name": "repository__search_code", "description": "Search code", "parameters": {"type": "object", "properties": {}}}}]


class AgentTraceabilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_traceability_turn_combines_rag_context_and_repository_mcp(self):
        FakeGateway.instances.clear()
        fake_session = {"messages": []}
        captured = {}

        async def fake_model_loop(messages, tools, gateway, model):
            captured["messages"] = messages
            captured["tools"] = tools
            captured["gateway"] = gateway
            captured["model"] = model
            return "JWT requirement matched to auth.py."

        with patch.object(agent, "get_session", return_value=fake_session), \
             patch.object(agent, "add_message"), \
             patch.object(agent, "retrieve", new=AsyncMock(return_value=[{
                 "filename": "Authentication Requirements.md", "chunk_index": 2,
                 "score": 0.91, "text": "Access tokens must expire after 30 minutes."
             }])), \
             patch.object(agent, "MCPToolGateway", FakeGateway), \
             patch.object(agent, "_run_model_loop", new=AsyncMock(side_effect=fake_model_loop)):
            result = await agent.run_chat(
                "session-1",
                "Does our implementation satisfy the authentication requirements?",
                "qwen2.5:latest",
            )

        self.assertEqual(FakeGateway.instances[0].servers, {"repository"})
        self.assertTrue(any("Authentication Requirements.md" in m.get("content", "") for m in captured["messages"]))
        self.assertEqual(captured["messages"][-1], {
            "role": "user",
            "content": "Does our implementation satisfy the authentication requirements?",
        })
        self.assertEqual(captured["tools"][0]["function"]["name"], "repository__search_code")
        self.assertEqual(captured["model"], "qwen2.5:latest")
        self.assertEqual(result["available_tool_servers"], ["repository"])
        self.assertEqual(result["sources"][0]["filename"], "Authentication Requirements.md")

    async def test_cancelled_chat_does_not_persist_its_user_message(self):
        started = asyncio.Event()

        async def wait_for_cancel(messages, tools, gateway, model):
            started.set()
            await asyncio.Event().wait()

        with patch.object(agent, "get_session", return_value={"messages": []}), \
             patch.object(agent, "add_message") as add_message, \
             patch.object(agent, "retrieve", new=AsyncMock(return_value=[])), \
             patch.object(agent, "select_tool_servers", return_value=set()), \
             patch.object(agent, "_run_model_loop", side_effect=wait_for_cancel):
            task = asyncio.create_task(agent.run_chat("session-1", "Update my question"))
            await started.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        add_message.assert_not_called()

    async def test_model_loop_executes_discovered_repository_tool_and_uses_result(self):
        class FakeResponse:
            def __init__(self, payload):
                self.payload = payload
            def raise_for_status(self):
                return None
            def json(self):
                return self.payload

        class FakeHttpClient:
            responses = [
                FakeResponse({"message": {"role": "assistant", "content": "", "tool_calls": [
                    {"function": {"name": "repository__search_code", "arguments": {"query": "JWT"}}}
                ]}}),
                FakeResponse({"message": {"role": "assistant", "content": "JWT implementation found in auth.py."}}),
            ]
            def __init__(self, *args, **kwargs):
                pass
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                return False
            async def post(self, *args, **kwargs):
                return self.responses.pop(0)

        class Gateway:
            def __init__(self):
                self.called = []
            async def call(self, name, arguments):
                self.called.append((name, arguments))
                return {"matches": [{"file": "src/auth.ts", "line": 12, "text": "jwt.verify(token)"}]}

        gateway = Gateway()
        tools = [{"type": "function", "function": {"name": "repository__search_code", "parameters": {}}}]
        with patch.object(agent.httpx, "AsyncClient", FakeHttpClient):
            answer = await agent._run_model_loop([{"role": "system", "content": "test"}], tools, gateway)

        self.assertEqual(answer, "JWT implementation found in auth.py.")
        self.assertEqual(gateway.called, [("repository__search_code", {"query": "JWT"})])

    async def test_model_loop_executes_text_json_tool_call_with_alias_name(self):
        class FakeResponse:
            def __init__(self, content):
                self.content = content
            def raise_for_status(self): return None
            def json(self):
                return {"message": {"role": "assistant", "content": self.content}}

        class FakeHttpClient:
            responses = [
                FakeResponse('{"name":"repository_get_repository_status","parameters":{}}'),
                FakeResponse("The current branch is main and the working tree is clean."),
            ]
            def __init__(self, *args, **kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False
            async def post(self, *args, **kwargs): return self.responses.pop(0)

        class Gateway:
            def __init__(self): self.called = []
            async def call(self, name, arguments):
                self.called.append((name, arguments))
                return {"branch": "main", "has_changes": False}

        gateway = Gateway()
        tools = [{"type": "function", "function": {
            "name": "repository__get_repository_status", "parameters": {}
        }}]
        messages = [{"role": "system", "content": "test"}]
        with patch.object(agent.httpx, "AsyncClient", FakeHttpClient):
            answer = await agent._run_model_loop(messages, tools, gateway)

        self.assertEqual(answer, "The current branch is main and the working tree is clean.")
        self.assertEqual(gateway.called, [("repository__get_repository_status", {})])
        self.assertEqual(
            [message["role"] for message in messages],
            ["system", "assistant", "tool", "assistant"],
        )

    async def test_explicit_file_read_routes_to_read_tool_before_model(self):
        class FakeHttpClient:
            @staticmethod
            async def post(*args, **kwargs):
                raise AssertionError("Explicit file reads should return tool content directly.")

            def __init__(self, *args, **kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False

        class Gateway:
            def __init__(self): self.called = []
            async def call(self, name, arguments):
                self.called.append((name, arguments))
                return {"path": arguments["path"], "start_line": 100,
                        "end_line": 101, "total_lines": 500,
                        "content": "100: def _remote_cache_dir():\n101: ...",
                        "truncated": True}

        gateway = Gateway()
        tools = [
            {"type": "function", "function": {
                "name": "repository__read_repository_file", "parameters": {}
            }},
            {"type": "function", "function": {
                "name": "repository__compare_remote_branches", "parameters": {}
            }},
        ]
        messages = [{"role": "user", "content":
                     "Read backend/app/mcp_servers/repository_server.py starting at line 100."}]
        with patch.object(agent.httpx, "AsyncClient", FakeHttpClient):
            answer = await agent._run_model_loop(messages, tools, gateway)

        self.assertIn("Contents of `backend/app/mcp_servers/repository_server.py`", answer)
        self.assertIn("100: def _remote_cache_dir():", answer)
        self.assertIn("additional lines remain", answer)
        self.assertEqual(gateway.called, [(
            "repository__read_repository_file",
            {"path": "backend/app/mcp_servers/repository_server.py", "start_line": 100},
        )])

    async def test_explicit_file_history_uses_and_displays_only_git_tool_results(self):
        class FakeHttpClient:
            @staticmethod
            async def post(*args, **kwargs):
                raise AssertionError("Commit history should not be generated by the model.")

            def __init__(self, *args, **kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False

        class Gateway:
            def __init__(self): self.called = []
            async def call(self, name, arguments):
                self.called.append((name, arguments))
                return {"path": arguments["path"], "commits": [
                    {"commit": "a1b2c3d", "date": "2026-12-01",
                     "subject": "Fix remote cache validation"},
                    {"commit": "e4f5a6b", "date": "2026-11-29",
                     "subject": "Add branch comparison tests"},
                ]}

        gateway = Gateway()
        tools = [
            {"type": "function", "function": {
                "name": "repository__get_file_history", "parameters": {}
            }},
            {"type": "function", "function": {
                "name": "repository__read_repository_file", "parameters": {}
            }},
        ]
        messages = [{"role": "user", "content":
                     "Show the recent commit history for backend/app/mcp_servers/repository_server.py"}]
        with patch.object(agent.httpx, "AsyncClient", FakeHttpClient):
            answer = await agent._run_model_loop(messages, tools, gateway)

        self.assertEqual(gateway.called, [(
            "repository__get_file_history",
            {"path": "backend/app/mcp_servers/repository_server.py"},
        )])
        self.assertIn("`a1b2c3d` | 2026-12-01 | Fix remote cache validation", answer)
        self.assertIn("`e4f5a6b` | 2026-11-29 | Add branch comparison tests", answer)
        self.assertNotIn("User1", answer)

    async def test_latest_commit_response_uses_only_git_tool_metadata(self):
        class FakeHttpClient:
            @staticmethod
            async def post(*args, **kwargs):
                raise AssertionError("Latest commit must come from Git, not model generation.")

            def __init__(self, *args, **kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False

        class Gateway:
            def __init__(self): self.called = []
            async def call(self, name, arguments):
                self.called.append((name, arguments))
                return {
                    "commit": "0123456789abcdef0123456789abcdef01234567",
                    "short_commit": "0123456",
                    "date": "2026-12-07T10:00:00+00:00",
                    "author": "Repository Test",
                    "subject": "Add latest commit tool",
                }

        gateway = Gateway()
        tools = [{"type": "function", "function": {
            "name": "repository__get_latest_commit", "parameters": {}
        }}]
        messages = [{"role": "user", "content": "show the last commit"}]
        with patch.object(agent.httpx, "AsyncClient", FakeHttpClient):
            answer = await agent._run_model_loop(messages, tools, gateway)

        self.assertEqual(gateway.called, [("repository__get_latest_commit", {})])
        self.assertIn("`0123456789abcdef0123456789abcdef01234567`", answer)
        self.assertIn("2026-12-07T10:00:00+00:00", answer)
        self.assertIn("Add latest commit tool", answer)
        self.assertNotIn("2023-", answer)

    async def test_current_commit_uses_latest_commit_tool(self):
        class FakeHttpClient:
            @staticmethod
            async def post(*args, **kwargs):
                raise AssertionError("Current commit must come from Git.")

            def __init__(self, *args, **kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False

        class Gateway:
            async def call(self, name, arguments):
                self.called = (name, arguments)
                return {
                    "commit": "abcdef0123456789",
                    "date": "2026-12-07T10:00:00+00:00",
                    "author": "Repository Test",
                    "subject": "Current local commit",
                }

        gateway = Gateway()
        tools = [{"type": "function", "function": {
            "name": "repository__get_latest_commit", "parameters": {}
        }}]
        messages = [{"role": "user", "content": "what is the current commit"}]
        with patch.object(agent.httpx, "AsyncClient", FakeHttpClient):
            answer = await agent._run_model_loop(messages, tools, gateway)

        self.assertEqual(gateway.called, ("repository__get_latest_commit", {}))
        self.assertIn("`abcdef0123456789`", answer)

    async def test_repository_overview_answers_branch_commit_and_uncommitted_files(self):
        class FakeHttpClient:
            @staticmethod
            async def post(*args, **kwargs):
                raise AssertionError("Repository overview should be answered from Git tools.")

            def __init__(self, *args, **kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False

        class Gateway:
            def __init__(self): self.called = []
            async def call(self, name, arguments):
                self.called.append((name, arguments))
                if name.endswith("__get_repository_status"):
                    return {"branch": "workbranch", "has_changes": True}
                if name.endswith("__get_latest_commit"):
                    return {
                        "commit": "1234567890abcdef",
                        "date": "2026-12-07T10:00:00+00:00",
                        "author": "Repository Test",
                        "subject": "Update feature",
                    }
                if name.endswith("__list_uncommitted_files"):
                    return {"files": [
                        {"path": "src/actual.py", "status": " M",
                         "staged": False, "unstaged": True, "untracked": False},
                    ]}
                raise AssertionError(f"Unexpected tool call: {name}")

        gateway = Gateway()
        tools = [
            {"type": "function", "function": {"name": name, "parameters": {}}}
            for name in (
                "repository__get_repository_status",
                "repository__get_latest_commit",
                "repository__list_uncommitted_files",
            )
        ]
        messages = [{"role": "user", "content":
                     "What branch am I on, what is the current commit, and do I have uncommitted changes?"}]
        with patch.object(agent.httpx, "AsyncClient", FakeHttpClient):
            answer = await agent._run_model_loop(messages, tools, gateway)

        self.assertEqual(
            gateway.called,
            [
                ("repository__get_repository_status", {}),
                ("repository__get_latest_commit", {}),
                ("repository__list_uncommitted_files", {}),
            ],
        )
        self.assertIn("Current branch: `workbranch`", answer)
        self.assertIn("`1234567890abcdef`", answer)
        self.assertIn("`src/actual.py` —  M (unstaged)", answer)

    async def test_explicit_local_branch_comparison_uses_only_git_file_results(self):
        class FakeHttpClient:
            @staticmethod
            async def post(*args, **kwargs):
                raise AssertionError("Local branch comparison should not be generated by the model.")

            def __init__(self, *args, **kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False

        class Gateway:
            def __init__(self): self.called = []
            async def call(self, name, arguments):
                self.called.append((name, arguments))
                return {
                    "base": "main",
                    "head": "workbranch",
                    "files": [
                        {"change": "M", "file": "src/actual.py"},
                        {"change": "A", "file": "docs/actual.md"},
                    ],
                    "stat": "2 files changed, 4 insertions(+), 1 deletion(-)",
                }

        gateway = Gateway()
        tools = [
            {"type": "function", "function": {
                "name": "repository__compare_branches", "parameters": {}
            }},
            {"type": "function", "function": {
                "name": "repository__compare_remote_branches", "parameters": {}
            }},
        ]
        messages = [{"role": "user", "content":
                     "Compare local branches main and workbranch. List the changed files."}]
        with patch.object(agent.httpx, "AsyncClient", FakeHttpClient):
            answer = await agent._run_model_loop(messages, tools, gateway)

        self.assertEqual(gateway.called, [(
            "repository__compare_branches", {"base": "main", "head": "workbranch"}
        )])
        self.assertIn("`M` `src/actual.py`", answer)
        self.assertIn("`A` `docs/actual.md`", answer)
        self.assertNotIn("file1.txt", answer)
        self.assertIn("2 files changed", answer)

    async def test_uncommitted_file_request_uses_git_status_result(self):
        class FakeHttpClient:
            @staticmethod
            async def post(*args, **kwargs):
                raise AssertionError("Uncommitted file list should not be generated by the model.")

            def __init__(self, *args, **kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False

        class Gateway:
            def __init__(self): self.called = []
            async def call(self, name, arguments):
                self.called.append((name, arguments))
                return {"count": 2, "files": [
                    {"path": "backend/app/tool_routing.py", "status": " M",
                     "staged": False, "unstaged": True, "untracked": False},
                    {"path": "backend/test_routing.py", "status": "??",
                     "staged": False, "unstaged": False, "untracked": True},
                ]}

        gateway = Gateway()
        tools = [{"type": "function", "function": {
            "name": "repository__list_uncommitted_files", "parameters": {}
        }}]
        messages = [{"role": "user", "content": "show the list of all uncommitted files"}]
        with patch.object(agent.httpx, "AsyncClient", FakeHttpClient):
            answer = await agent._run_model_loop(messages, tools, gateway)

        self.assertEqual(gateway.called, [("repository__list_uncommitted_files", {})])
        self.assertIn("`backend/app/tool_routing.py` —  M (unstaged)", answer)
        self.assertIn("`backend/test_routing.py` — ?? (untracked)", answer)
        self.assertNotIn("backend/app/agent.py", answer)

    async def test_explicit_gitlab_branch_list_uses_configured_project_and_paginates(self):
        class FakeHttpClient:
            @staticmethod
            async def post(*args, **kwargs):
                raise AssertionError("Explicit GitLab branch listing should use the MCP tool directly.")

            def __init__(self, *args, **kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False

        class Gateway:
            def __init__(self):
                self.called = []

            async def call(self, name, arguments):
                self.called.append((name, arguments))
                if arguments["page"] == 1:
                    return [{"name": f"branch-{index}", "sha": f"sha-{index}",
                             "protected": False} for index in range(100)]
                return [{"name": "last-branch", "sha": "sha-last",
                         "protected": True}]

        messages = [
            {"role": "system", "content":
             "The configured GitLab project is acme/demo. "
             "Use this project path for GitLab MCP calls; do not query another project."},
            {"role": "user", "content":
             "List all remote GitLab branches for the configured project."},
        ]
        gateway = Gateway()
        tools = [{"type": "function", "function": {
            "name": "gitlab__list_branches", "parameters": {}
        }}]

        with patch.object(agent.httpx, "AsyncClient", FakeHttpClient):
            answer = await agent._run_model_loop(messages, tools, gateway)

        self.assertEqual(len(gateway.called), 2)
        self.assertEqual(gateway.called[0], (
            "gitlab__list_branches",
            {"id": "acme/demo", "page": 1, "per_page": 100},
        ))
        self.assertEqual(gateway.called[1][1]["page"], 2)
        self.assertEqual(gateway.called[1][1]["per_page"], 100)
        self.assertIn("Branches in `acme/demo` (101)", answer)
        self.assertIn("- `last-branch`", answer)
        self.assertNotIn("gitlab__search", answer)

    async def test_explicit_gitlab_branch_list_fails_clearly_if_tool_is_missing(self):
        class FakeHttpClient:
            @staticmethod
            async def post(*args, **kwargs):
                raise AssertionError("Missing GitLab branch tool must not fall back to model output.")

            def __init__(self, *args, **kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False

        class Gateway:
            async def call(self, *args, **kwargs):
                raise AssertionError("No tool should be called when branch listing is unavailable.")

        messages = [{"role": "user", "content":
                     "List all remote GitLab branches for the configured project."}]
        tools = [{"type": "function", "function": {
            "name": "gitlab__get_repository_file", "parameters": {}
        }}]

        with patch.object(agent.httpx, "AsyncClient", FakeHttpClient):
            answer = await agent._run_model_loop(messages, tools, Gateway())

        self.assertIn("did not expose a branch-listing tool", answer)

    async def test_explicit_gitlab_file_read_uses_configured_project_tool(self):
        class FakeHttpClient:
            @staticmethod
            async def post(*args, **kwargs):
                raise AssertionError("Explicit GitLab file reads should use the MCP tool directly.")

            def __init__(self, *args, **kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False

        class Gateway:
            def __init__(self):
                self.called = []

            async def call(self, name, arguments):
                self.called.append((name, arguments))
                return {"content": "source from GitLab"}

        messages = [
            {"role": "system", "content":
             "The configured GitLab project is acme/demo. "
             "Use this project path for GitLab MCP calls; do not query another project."},
            {"role": "user", "content": "Read backend/app/agent.py from GitLab"},
        ]
        gateway = Gateway()
        tools = [{"type": "function", "function": {
            "name": "gitlab__get_repository_file", "parameters": {}
        }}]

        with patch.object(agent.httpx, "AsyncClient", FakeHttpClient):
            answer = await agent._run_model_loop(messages, tools, gateway)

        self.assertEqual(gateway.called, [(
            "gitlab__get_repository_file",
            {"project_id": "acme/demo", "file_path": "backend/app/agent.py", "ref": "HEAD"},
        )])
        self.assertIn("GitLab file contents for `backend/app/agent.py`", answer)
        self.assertIn("source from GitLab", answer)

    async def test_model_loop_reports_tool_error_without_follow_up_generation(self):
        class FakeResponse:
            def raise_for_status(self): return None
            def json(self):
                return {"message": {"role": "assistant", "content": "", "tool_calls": [
                    {"function": {"name": "gitlab__list_branches", "arguments": {
                        "owner": "example", "repo": "sample"
                    }}}
                ]}}

        class FakeHttpClient:
            calls = 0
            def __init__(self, *args, **kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False
            async def post(self, *args, **kwargs):
                type(self).calls += 1
                return FakeResponse()

        class Gateway:
            async def call(self, name, arguments):
                return {"error": "remote cache needs repair"}

        tools = [{"type": "function", "function": {"name": "gitlab__list_branches", "parameters": {}}}]
        with patch.object(agent.httpx, "AsyncClient", FakeHttpClient):
            answer = await agent._run_model_loop([{"role": "system", "content": "test"}], tools, Gateway())

        self.assertEqual(answer, "I couldn't complete the requested operation: remote cache needs repair")
        self.assertEqual(FakeHttpClient.calls, 1)

    async def test_general_question_does_not_start_any_mcp_gateway(self):
        fake_session = {"messages": []}
        with patch.object(agent, "get_session", return_value=fake_session), \
             patch.object(agent, "add_message"), \
             patch.object(agent, "retrieve", new=AsyncMock(return_value=[])), \
             patch.object(agent, "MCPToolGateway") as gateway_class, \
             patch.object(agent, "_run_model_loop", new=AsyncMock(return_value="An API is an interface.")):
            result = await agent.run_chat("session-2", "Explain what an API is.")
        gateway_class.assert_not_called()
        self.assertEqual(result["available_tool_servers"], [])

    async def test_model_loop_sends_selected_model_to_ollama(self):
        class FakeResponse:
            def raise_for_status(self): pass
            def json(self):
                return {"message": {"role": "assistant", "content": "Answer"}}

        class FakeHttpClient:
            request_payload = None
            def __init__(self, *args, **kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False
            async def post(self, url, json):
                type(self).request_payload = json
                return FakeResponse()

        with patch.object(agent.httpx, "AsyncClient", FakeHttpClient):
            answer = await agent._run_model_loop(
                [{"role": "user", "content": "Hello"}], [], None, "qwen2.5:latest"
            )

        self.assertEqual(answer, "Answer")
        self.assertEqual(FakeHttpClient.request_payload["model"], "qwen2.5:latest")

    async def test_remote_diff_is_preserved_for_frontend_and_compacted_for_model(self):
        class FakeResponse:
            def __init__(self, payload): self.payload = payload
            def raise_for_status(self): return None
            def json(self): return self.payload

        class FakeHttpClient:
            responses = [
                FakeResponse({"message": {"role": "assistant", "content": "", "tool_calls": [
                    {"function": {"name": "repository__compare_remote_branches", "arguments": {"source_branch": "feature/a", "target_branch": "develop"}}}
                ]}}),
                FakeResponse({"message": {"role": "assistant", "content": "The source branch has one file change."}}),
            ]
            def __init__(self, *args, **kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False
            async def post(self, *args, **kwargs): return self.responses.pop(0)

        class Gateway:
            def __init__(self): self.structured_results = []
            async def call(self, name, arguments):
                return {"source_branch": "feature/a", "target_branch": "develop", "files": [
                    {"path": "src/a.py", "change_type": "modified", "binary": False,
                     "additions": 1, "deletions": 0, "diff": "FULL_AUTHORITATIVE_PATCH", "hunks": []}
                ], "complete": True}

        gateway = Gateway()
        tools = [{"type": "function", "function": {"name": "repository__compare_remote_branches", "parameters": {}}}]
        messages = [{"role": "system", "content": "test"}]
        with patch.object(agent.httpx, "AsyncClient", FakeHttpClient):
            answer = await agent._run_model_loop(messages, tools, gateway)
        self.assertIn("one file change", answer)
        self.assertEqual(len(gateway.structured_results), 1)
        self.assertIn("FULL_AUTHORITATIVE_PATCH", gateway.structured_results[0]["result"]["files"][0]["diff"])
        model_tool_message = next(m for m in messages if m.get("role") == "tool")
        self.assertNotIn("FULL_AUTHORITATIVE_PATCH", model_tool_message["content"])



if __name__ == "__main__":
    unittest.main(verbosity=2)
