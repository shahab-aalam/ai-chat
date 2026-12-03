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
        fake_session = {"messages": [{"role": "user", "content": "Does our implementation satisfy the authentication requirements?"}]}
        captured = {}

        async def fake_model_loop(messages, tools, gateway):
            captured["messages"] = messages
            captured["tools"] = tools
            captured["gateway"] = gateway
            return "JWT requirement matched to auth.py."

        with patch.object(agent, "get_session", return_value=fake_session), \
             patch.object(agent, "add_message"), \
             patch.object(agent, "retrieve", new=AsyncMock(return_value=[{
                 "filename": "Authentication Requirements.md", "chunk_index": 2,
                 "score": 0.91, "text": "Access tokens must expire after 30 minutes."
             }])), \
             patch.object(agent, "MCPToolGateway", FakeGateway), \
             patch.object(agent, "_run_model_loop", new=AsyncMock(side_effect=fake_model_loop)):
            result = await agent.run_chat("session-1", "Does our implementation satisfy the authentication requirements?")

        self.assertEqual(FakeGateway.instances[0].servers, {"repository"})
        self.assertTrue(any("Authentication Requirements.md" in m.get("content", "") for m in captured["messages"]))
        self.assertEqual(captured["tools"][0]["function"]["name"], "repository__search_code")
        self.assertEqual(result["available_tool_servers"], ["repository"])
        self.assertEqual(result["sources"][0]["filename"], "Authentication Requirements.md")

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

    async def test_model_loop_reports_tool_error_without_follow_up_generation(self):
        class FakeResponse:
            def raise_for_status(self): return None
            def json(self):
                return {"message": {"role": "assistant", "content": "", "tool_calls": [
                    {"function": {"name": "repository__list_remote_branches", "arguments": {}}}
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

        tools = [{"type": "function", "function": {"name": "repository__list_remote_branches", "parameters": {}}}]
        with patch.object(agent.httpx, "AsyncClient", FakeHttpClient):
            answer = await agent._run_model_loop([{"role": "system", "content": "test"}], tools, Gateway())

        self.assertEqual(answer, "I couldn't complete the requested operation: remote cache needs repair")
        self.assertEqual(FakeHttpClient.calls, 1)

    async def test_general_question_does_not_start_any_mcp_gateway(self):
        fake_session = {"messages": [{"role": "user", "content": "Explain what an API is."}]}
        with patch.object(agent, "get_session", return_value=fake_session), \
             patch.object(agent, "add_message"), \
             patch.object(agent, "retrieve", new=AsyncMock(return_value=[])), \
             patch.object(agent, "MCPToolGateway") as gateway_class, \
             patch.object(agent, "_run_model_loop", new=AsyncMock(return_value="An API is an interface.")):
            result = await agent.run_chat("session-2", "Explain what an API is.")
        gateway_class.assert_not_called()
        self.assertEqual(result["available_tool_servers"], [])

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
