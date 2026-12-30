import asyncio
import json
import os
import socket
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_support import install_mcp_import_stub
install_mcp_import_stub()

from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from app.mcp_client import (
    GITLAB_MCP_URL,
    FileTokenStorage,
    MCPToolGateway,
    SERVERS,
)


class MCPClientConfigurationTests(unittest.TestCase):
    def test_local_servers_and_gitlab_http_server_are_registered(self):
        self.assertEqual(set(SERVERS), {"calculator", "countries", "repository", "gitlab"})
        self.assertTrue(all(
            SERVERS[name]["kind"] == "python"
            for name in ("calculator", "countries", "repository")
        ))
        self.assertEqual(SERVERS["gitlab"]["kind"], "gitlab_http")

    def test_repository_server_uses_our_python_module(self):
        self.assertEqual(SERVERS["repository"]["module"], "app.mcp_servers.repository_server")

    def test_gateway_rejects_unknown_server(self):
        with self.assertRaisesRegex(ValueError, "Unknown MCP server"):
            MCPToolGateway({"brave_search"})

    def test_gateway_can_be_scoped_to_repository_only(self):
        gateway = MCPToolGateway({"repository"})
        self.assertEqual(gateway.requested_servers, {"repository"})

    def test_gitlab_oauth_uses_local_callback_and_mcp_scope(self):
        gateway = MCPToolGateway({"gitlab"})
        auth, callback = gateway._gitlab_auth()

        self.assertEqual(GITLAB_MCP_URL, "https://gitlab.com/api/v4/mcp")
        self.assertEqual(auth.context.client_metadata.scope, "mcp")
        self.assertEqual(
            str(auth.context.client_metadata.redirect_uris[0]),
            "http://127.0.0.1:8765/oauth/callback",
        )
        self.assertEqual(auth.context.client_metadata.token_endpoint_auth_method, "none")
        self.assertEqual(callback.port, 8765)

    def test_oauth_callback_returns_authorization_code_and_state(self):
        async def receive_callback():
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                port = listener.getsockname()[1]
            callback = MCPToolGateway({"gitlab"})._gitlab_auth()[1]
            callback.port = port
            with patch("app.mcp_client.webbrowser.open", return_value=True):
                await callback.redirect("https://gitlab.com/oauth/authorize")
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(
                b"GET /oauth/callback?code=auth-code&state=oauth-state HTTP/1.1\r\n"
                b"Host: 127.0.0.1\r\nConnection: close\r\n\r\n"
            )
            await writer.drain()
            response = await reader.read()
            writer.close()
            await writer.wait_closed()
            result = await callback.wait_for_code()
            await callback.close()
            return response, result

        response, result = asyncio.run(receive_callback())

        self.assertIn(b"authorization completed", response)
        self.assertEqual(result, ("auth-code", "oauth-state"))

    def test_oauth_credentials_are_persisted_without_losing_client_info(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "oauth.json"
            storage = FileTokenStorage(path)
            tokens = OAuthToken(access_token="access-test", refresh_token="refresh-test")
            client = OAuthClientInformationFull(
                client_id="client-test",
                redirect_uris=["http://127.0.0.1:8765/oauth/callback"],
            )

            asyncio.run(storage.set_tokens(tokens))
            asyncio.run(storage.set_client_info(client))

            self.assertEqual(asyncio.run(storage.get_tokens()).access_token, "access-test")
            self.assertEqual(asyncio.run(storage.get_client_info()).client_id, "client-test")
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["tokens"]["refresh_token"], "refresh-test")

    def test_gitlab_chat_tools_exclude_mutations(self):
        gateway = MCPToolGateway({"gitlab"})
        gateway.tool_routes.update({
            "gitlab__list_branches": ("gitlab", "list_branches"),
            "gitlab__save_merge_request": ("gitlab", "save_merge_request"),
        })
        gateway.discovered_tools.update({
            "gitlab__list_branches": SimpleNamespace(
                inputSchema={"type": "object"}, description="List branches"
            ),
            "gitlab__save_merge_request": SimpleNamespace(
                inputSchema={"type": "object"}, description="Create an MR"
            ),
        })

        tools = asyncio.run(gateway.list_ollama_tools())

        self.assertEqual([tool["function"]["name"] for tool in tools], ["gitlab__list_branches"])

    def test_gitlab_calls_are_scoped_to_configured_project(self):
        gateway = MCPToolGateway({"gitlab"})
        with patch.dict(
            os.environ,
            {"GIT_REMOTE_URL": "https://gitlab.com/group/subgroup/project.git"},
            clear=False,
        ):
            arguments = gateway._scope_gitlab_arguments("list_branches", {"page": 2})
            self.assertEqual(arguments, {
                "page": 2,
                "id": "group/subgroup/project",
            })
            with self.assertRaisesRegex(ValueError, "limited to the configured project"):
                gateway._scope_gitlab_arguments(
                    "list_branches", {"id": "another/project"}
                )
            with self.assertRaisesRegex(ValueError, "not allowed"):
                gateway._scope_gitlab_arguments("save_merge_request", {})

    def test_gateway_returns_resource_text_without_object_representation(self):
        class Session:
            async def call_tool(self, name, arguments):
                return SimpleNamespace(
                    isError=False,
                    structuredContent=None,
                    content=[
                        SimpleNamespace(text="download complete"),
                        SimpleNamespace(
                            resource=SimpleNamespace(text="# README contents")
                        ),
                    ],
                )

        gateway = MCPToolGateway({"gitlab"})
        gateway.tool_routes["gitlab__get_repository_file"] = (
            "gitlab", "get_repository_file"
        )
        gateway.sessions["gitlab"] = Session()

        with patch.dict(
            os.environ,
            {"GIT_REMOTE_URL": "https://gitlab.com/group/demo.git"},
            clear=False,
        ):
            result = asyncio.run(
                gateway.call("gitlab__get_repository_file", {
                    "project_id": "group/demo",
                    "file_path": "README.md",
                    "ref": "HEAD",
                })
            )

        self.assertEqual(result, "# README contents")


if __name__ == "__main__":
    unittest.main(verbosity=2)
