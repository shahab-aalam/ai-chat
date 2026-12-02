import unittest
from test_support import install_mcp_import_stub
install_mcp_import_stub()

from app.mcp_client import MCPToolGateway, SERVERS


class MCPClientConfigurationTests(unittest.TestCase):
    def test_only_three_local_servers_are_registered(self):
        self.assertEqual(set(SERVERS), {"calculator", "countries", "repository"})
        self.assertTrue(all(item["kind"] == "python" for item in SERVERS.values()))

    def test_repository_server_uses_our_python_module(self):
        self.assertEqual(SERVERS["repository"]["module"], "app.mcp_servers.repository_server")

    def test_gateway_rejects_unknown_server(self):
        with self.assertRaisesRegex(ValueError, "Unknown MCP server"):
            MCPToolGateway({"brave_search"})

    def test_gateway_can_be_scoped_to_repository_only(self):
        gateway = MCPToolGateway({"repository"})
        self.assertEqual(gateway.requested_servers, {"repository"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
