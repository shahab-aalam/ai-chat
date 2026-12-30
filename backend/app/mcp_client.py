import asyncio
import html
import json
import logging
import os
import sys
import threading
import webbrowser
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from mcp import ClientSession, StdioServerParameters
from mcp.client.auth import OAuthClientProvider
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamablehttp_client
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthToken

from .mcp_servers import repository_server

logger = logging.getLogger(__name__)
BACKEND_DIR = Path(__file__).resolve().parent.parent
GITLAB_MCP_URL = "https://gitlab.com/api/v4/mcp"
GITLAB_READ_TOOLS = {
    "get_commit",
    "get_merge_request",
    "get_repository_file",
    "list_branches",
    "list_commits",
    "list_merge_requests",
    "list_repository_tree",
}
GITLAB_WRITE_TOOLS = {"save_merge_request"}

# Keep remote writes out of model-visible tools; confirmed workflows call them explicitly.
SERVERS = {
    "calculator": {"kind": "python", "module": "app.mcp_servers.calculator_server"},
    "countries": {"kind": "python", "module": "app.mcp_servers.countries_server"},
    "repository": {"kind": "python", "module": "app.mcp_servers.repository_server"},
    "gitlab": {"kind": "gitlab_http"},
}


class FileTokenStorage:
    """Persist GitLab OAuth client metadata and tokens outside source control."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Could not read GitLab OAuth credentials at {self.path}.") from exc
        if not isinstance(data, dict):
            raise RuntimeError(f"GitLab OAuth credential file has an invalid format: {self.path}")
        return data

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        try:
            temporary.write_text(json.dumps(data), encoding="utf-8")
            try:
                temporary.chmod(0o600)
            except OSError:
                logger.warning("Could not restrict permissions on GitLab OAuth credential file.")
            temporary.replace(self.path)
            try:
                self.path.chmod(0o600)
            except OSError:
                logger.warning("Could not restrict permissions on GitLab OAuth credential file.")
        except OSError as exc:
            raise RuntimeError(f"Could not save GitLab OAuth credentials at {self.path}.") from exc
        finally:
            if temporary.exists():
                temporary.unlink()

    async def get_tokens(self) -> OAuthToken | None:
        with self._lock:
            value = self._load().get("tokens")
        return OAuthToken.model_validate(value) if value else None

    async def set_tokens(self, tokens: OAuthToken) -> None:
        with self._lock:
            data = self._load()
            data["tokens"] = tokens.model_dump(mode="json")
            self._save(data)

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        with self._lock:
            value = self._load().get("client_info")
        return OAuthClientInformationFull.model_validate(value) if value else None

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        with self._lock:
            data = self._load()
            data["client_info"] = client_info.model_dump(mode="json")
            self._save(data)


class LocalOAuthCallback:
    """Receive the MCP OAuth redirect on loopback and open the system browser."""

    def __init__(self, redirect_uri: str):
        parsed = urlsplit(redirect_uri)
        self.host = parsed.hostname or "127.0.0.1"
        self.port = parsed.port or 8765
        self.path = parsed.path
        self.server: asyncio.Server | None = None
        self.result: asyncio.Future[tuple[str, str | None]] | None = None
        self.error: str | None = None

    async def redirect(self, authorization_url: str) -> None:
        self.result = asyncio.get_running_loop().create_future()
        try:
            self.server = await asyncio.start_server(
                self._handle_request, host=self.host, port=self.port
            )
        except OSError as exc:
            raise RuntimeError(
                f"GitLab OAuth callback port {self.port} is unavailable. "
                "Set GITLAB_OAUTH_CALLBACK_PORT to a free local port and restart the backend."
            ) from exc
        opened = await asyncio.to_thread(webbrowser.open, authorization_url, 1, True)
        if not opened:
            raise RuntimeError(
                "Could not open a browser for GitLab authorization. "
                "Run the backend on the desktop where you can complete OAuth in a browser."
            )

    async def _handle_request(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            request_line = await asyncio.wait_for(reader.readline(), timeout=5)
            parts = request_line.decode("ascii", errors="replace").split()
            if len(parts) != 3 or parts[0] != "GET":
                await reader.readuntil(b"\r\n\r\n")
                await self._respond(writer, 400, "Invalid OAuth callback.")
                return
            await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5)
            parsed = urlsplit(parts[1])
            if parsed.path != self.path:
                await self._respond(writer, 404, "OAuth callback path not found.")
                return
            query = parse_qs(parsed.query)
            code = query.get("code", [""])[0]
            state = query.get("state", [None])[0]
            error = query.get("error_description", query.get("error", [""]))[0]
            if error:
                self.error = error
                if self.result is not None and not self.result.done():
                    self.result.set_exception(RuntimeError(f"GitLab OAuth authorization failed: {error}"))
            elif code and self.result is not None and not self.result.done():
                self.result.set_result((code, state))
            await self._respond(
                writer,
                200 if code else 400,
                "GitLab authorization completed. You can close this tab."
                if code else "GitLab authorization did not return a code. Return to the app.",
            )
        except (asyncio.IncompleteReadError, asyncio.TimeoutError):
            await self._respond(writer, 400, "Incomplete OAuth callback.")
        finally:
            writer.close()
            await writer.wait_closed()

    @staticmethod
    async def _respond(
        writer: asyncio.StreamWriter, status: int, message: str
    ) -> None:
        reason = "OK" if status == 200 else "Bad Request" if status == 400 else "Not Found"
        body = (
            "<!doctype html><meta charset=utf-8><title>GitLab authorization</title>"
            f"<p>{html.escape(message)}</p>"
        ).encode("utf-8")
        writer.write(
            f"HTTP/1.1 {status} {reason}\r\n"
            "Content-Type: text/html; charset=utf-8\r\n"
            "Connection: close\r\n"
            f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
            + body
        )
        await writer.drain()

    async def wait_for_code(self) -> tuple[str, str | None]:
        if self.result is None:
            raise RuntimeError("GitLab OAuth callback listener was not started.")
        try:
            return await asyncio.wait_for(
                self.result, timeout=float(os.getenv("GITLAB_OAUTH_TIMEOUT", "300"))
            )
        except asyncio.TimeoutError as exc:
            raise TimeoutError("GitLab OAuth authorization timed out.") from exc

    async def close(self) -> None:
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()
            self.server = None


class MCPToolGateway:
    """Starts only selected MCP servers and exposes their discovered tools to Ollama."""

    def __init__(self, server_names: set[str] | None = None, *, allow_gitlab_writes: bool = False):
        self.stack = AsyncExitStack()
        self.requested_servers = set(server_names) if server_names is not None else set(SERVERS)
        unknown = self.requested_servers.difference(SERVERS)
        if unknown:
            raise ValueError(f"Unknown MCP server(s): {', '.join(sorted(unknown))}")
        self.allow_gitlab_writes = allow_gitlab_writes
        self.sessions: dict[str, ClientSession] = {}
        self.tool_routes: dict[str, tuple[str, str]] = {}
        self.discovered_tools: dict[str, dict[str, Any]] = {}
        self.structured_results: list[dict[str, Any]] = []

    def _server_parameters(self, server_name: str) -> StdioServerParameters:
        config = SERVERS[server_name]
        if config["kind"] != "python":
            raise ValueError(f"Server '{server_name}' does not use stdio parameters.")
        return StdioServerParameters(
            command=sys.executable,
            args=["-m", config["module"]],
            cwd=str(BACKEND_DIR),
            env=os.environ.copy(),
        )

    def _gitlab_auth(self) -> tuple[OAuthClientProvider, LocalOAuthCallback]:
        callback_port = int(os.getenv("GITLAB_OAUTH_CALLBACK_PORT", "8765"))
        redirect_uri = f"http://127.0.0.1:{callback_port}/oauth/callback"
        metadata = OAuthClientMetadata(
            redirect_uris=[redirect_uri],
            scope="mcp",
            client_name="AI Chat GitLab MCP",
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
            token_endpoint_auth_method="none",
        )
        storage_path = Path(os.getenv(
            "GITLAB_OAUTH_TOKEN_PATH",
            str(BACKEND_DIR / "data" / "gitlab_mcp_oauth.json"),
        )).expanduser()
        if not storage_path.is_absolute():
            storage_path = BACKEND_DIR / storage_path
        callback = LocalOAuthCallback(redirect_uri)
        provider = OAuthClientProvider(
            server_url=GITLAB_MCP_URL,
            client_metadata=metadata,
            storage=FileTokenStorage(storage_path.resolve()),
            redirect_handler=callback.redirect,
            callback_handler=callback.wait_for_code,
            timeout=float(os.getenv("GITLAB_OAUTH_TIMEOUT", "300")),
        )
        return provider, callback

    async def __aenter__(self):
        await self.stack.__aenter__()
        try:
            for server_name in (name for name in SERVERS if name in self.requested_servers):
                if server_name == "gitlab":
                    await self._connect_gitlab()
                else:
                    params = self._server_parameters(server_name)
                    read_stream, write_stream = await self.stack.enter_async_context(
                        stdio_client(params)
                    )
                    session = await self.stack.enter_async_context(
                        ClientSession(read_stream, write_stream)
                    )
                    await session.initialize()
                    self._register_tools(server_name, session, await session.list_tools())
            return self
        except Exception:
            await self.stack.aclose()
            raise

    async def _connect_gitlab(self) -> None:
        repository_server._remote_project_path()
        auth, callback = self._gitlab_auth()
        try:
            read_stream, write_stream, _ = await self.stack.enter_async_context(
                streamablehttp_client(
                    GITLAB_MCP_URL,
                    headers={
                        "X-Gitlab-Enabled-Mcp-Server-Toolsets": "core,repository,merge_requests",
                    },
                    auth=auth,
                )
            )
            session = await self.stack.enter_async_context(
                ClientSession(read_stream, write_stream)
            )
            await session.initialize()
            self._register_tools("gitlab", session, await session.list_tools())
        finally:
            await callback.close()

    def _register_tools(self, server_name: str, session: ClientSession, discovered) -> None:
        self.sessions[server_name] = session
        logger.info("MCP DISCOVERY | server=%s tools=%s",
                    server_name, [tool.name for tool in discovered.tools])
        for tool in discovered.tools:
            public_name = f"{server_name}__{tool.name}"
            self.tool_routes[public_name] = (server_name, tool.name)
            self.discovered_tools[public_name] = tool

    async def __aexit__(self, exc_type, exc, tb):
        await self.stack.aclose()

    async def list_ollama_tools(self, allowed_servers: set[str] | None = None):
        definitions = []
        for public_name, (server_name, original_name) in self.tool_routes.items():
            if allowed_servers is not None and server_name not in allowed_servers:
                continue
            if server_name == "gitlab" and original_name not in GITLAB_READ_TOOLS:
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

    def _scope_gitlab_arguments(
        self, original_name: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        allowed = GITLAB_READ_TOOLS | (
            GITLAB_WRITE_TOOLS if self.allow_gitlab_writes else set()
        )
        if original_name not in allowed:
            raise ValueError(f"GitLab MCP tool '{original_name}' is not allowed in this operation.")
        project_path = repository_server._remote_project_path()
        scoped = dict(arguments)
        if "url" in scoped:
            raise ValueError("GitLab MCP calls must use the configured project path, not a URL.")
        for key in ("id", "project_id"):
            if key in scoped and str(scoped[key]) != project_path:
                raise ValueError("GitLab MCP access is limited to the configured project.")
        identifier = "id" if original_name == "list_branches" else "project_id"
        scoped[identifier] = project_path
        return scoped

    async def call(self, public_name: str, arguments: dict[str, Any]):
        if public_name not in self.tool_routes:
            raise ValueError(f"Unknown MCP tool: {public_name}")
        server_name, original_name = self.tool_routes[public_name]
        if server_name == "gitlab":
            arguments = self._scope_gitlab_arguments(original_name, arguments)
        logger.info("MCP CALL | server=%s tool=%s args=%s", server_name, original_name, arguments)
        result = await self.sessions[server_name].call_tool(original_name, arguments=arguments)
        if getattr(result, "isError", getattr(result, "is_error", False)):
            raise RuntimeError(f"MCP tool returned an error: {result.content}")
        structured = getattr(result, "structuredContent", getattr(result, "structured_content", None))
        if structured is not None:
            return structured
        content = result.content
        resource_texts = []
        for item in content:
            resource = (item.get("resource") if isinstance(item, dict)
                        else getattr(item, "resource", None))
            resource_text = (resource.get("text") if isinstance(resource, dict)
                             else getattr(resource, "text", None))
            if isinstance(resource_text, str):
                resource_texts.append(resource_text)
        if resource_texts:
            return "\n".join(resource_texts)
        return "\n".join(
            item.get("text", str(item)) if isinstance(item, dict)
            else getattr(item, "text", str(item))
            for item in content
        )
