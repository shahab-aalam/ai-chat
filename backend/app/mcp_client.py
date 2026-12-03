import logging
import os
import sys
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

logger = logging.getLogger(__name__)
BACKEND_DIR = Path(__file__).resolve().parent.parent

# All three are locally developed Python MCP servers.
SERVERS = {
    "calculator": {"kind": "python", "module": "app.mcp_servers.calculator_server"},
    "countries": {"kind": "python", "module": "app.mcp_servers.countries_server"},
    "repository": {"kind": "python", "module": "app.mcp_servers.repository_server"},
}


class MCPToolGateway:
    """Starts only the selected MCP servers and exposes their discovered tools to Ollama."""

    def __init__(self, server_names: set[str] | None = None):
        self.stack = AsyncExitStack()
        self.requested_servers = set(server_names) if server_names is not None else set(SERVERS)
        unknown = self.requested_servers.difference(SERVERS)
        if unknown:
            raise ValueError(f"Unknown MCP server(s): {', '.join(sorted(unknown))}")
        self.sessions: dict[str, ClientSession] = {}
        self.tool_routes: dict[str, tuple[str, str]] = {}
        self.discovered_tools: dict[str, dict[str, Any]] = {}
        self.structured_results: list[dict[str, Any]] = []

    def _server_parameters(self, server_name: str) -> StdioServerParameters:
        env = os.environ.copy()
        config = SERVERS[server_name]

        if config["kind"] == "python":
            return StdioServerParameters(
                command=sys.executable,
                args=["-m", config["module"]],
                cwd=str(BACKEND_DIR),
                env=env,
            )

        raise ValueError(f"Unsupported MCP server configuration: {server_name}")

    async def __aenter__(self):
        await self.stack.__aenter__()
        try:
            # Keep deterministic startup order for repeatable demonstrations and logs.
            for server_name in (name for name in SERVERS if name in self.requested_servers):
                params = self._server_parameters(server_name)
                read_stream, write_stream = await self.stack.enter_async_context(stdio_client(params))
                session = await self.stack.enter_async_context(ClientSession(read_stream, write_stream))
                await session.initialize()
                self.sessions[server_name] = session
                discovered = await session.list_tools()
                logger.info("MCP DISCOVERY | server=%s tools=%s",
                            server_name, [tool.name for tool in discovered.tools])
                for tool in discovered.tools:
                    public_name = f"{server_name}__{tool.name}"
                    self.tool_routes[public_name] = (server_name, tool.name)
                    self.discovered_tools[public_name] = tool
            return self
        except Exception:
            await self.stack.aclose()
            raise

    async def __aexit__(self, exc_type, exc, tb):
        await self.stack.aclose()

    async def list_ollama_tools(self, allowed_servers: set[str] | None = None):
        definitions = []
        for public_name, (server_name, original_name) in self.tool_routes.items():
            if allowed_servers is not None and server_name not in allowed_servers:
                continue
            tool = self.discovered_tools[public_name]
            schema = (getattr(tool, "inputSchema", None)
                      or getattr(tool, "input_schema", None)
                      or {"type": "object", "properties": {}})
            definitions.append({
                "type": "function",
                "function": {
                    "name": public_name,
                    "description": tool.description or f"Tool {original_name} from {server_name} MCP server.",
                    "parameters": schema,
                },
            })
        return definitions

    async def call(self, public_name: str, arguments: dict[str, Any]):
        if public_name not in self.tool_routes:
            raise ValueError(f"Unknown MCP tool: {public_name}")
        server_name, original_name = self.tool_routes[public_name]
        logger.info("MCP CALL | server=%s tool=%s args=%s", server_name, original_name, arguments)
        result = await self.sessions[server_name].call_tool(original_name, arguments=arguments)
        if getattr(result, "isError", getattr(result, "is_error", False)):
            raise RuntimeError(f"MCP tool returned an error: {result.content}")
        structured = getattr(result, "structuredContent", getattr(result, "structured_content", None))
        if structured is not None:
            return structured
        return "\n".join(getattr(item, "text", str(item)) for item in result.content)
