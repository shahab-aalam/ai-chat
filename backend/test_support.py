"""Minimal import shim for unit tests when the MCP SDK is not installed.

The shim only permits importing application modules. It is not used by the
stdio integration test and cannot be mistaken for a real MCP transport.
"""
import sys
import types


def install_mcp_import_stub():
    if "mcp" in sys.modules:
        return
    try:
        import mcp  # noqa: F401
        return
    except ImportError:
        pass

    root = types.ModuleType("mcp")
    class ClientSession:  # pragma: no cover - import-only stub
        pass
    class StdioServerParameters:  # pragma: no cover - import-only stub
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)
    root.ClientSession = ClientSession
    root.StdioServerParameters = StdioServerParameters

    client = types.ModuleType("mcp.client")
    stdio = types.ModuleType("mcp.client.stdio")
    async def stdio_client(*args, **kwargs):  # pragma: no cover
        raise RuntimeError("MCP SDK is required for stdio integration tests")
    stdio.stdio_client = stdio_client

    server = types.ModuleType("mcp.server")
    fastmcp = types.ModuleType("mcp.server.fastmcp")
    class FastMCP:  # pragma: no cover - decorator-only test stub
        def __init__(self, name):
            self.name = name
        def tool(self):
            return lambda fn: fn
        def run(self, *args, **kwargs):
            raise RuntimeError("MCP SDK is required to run an MCP server")
    fastmcp.FastMCP = FastMCP

    sys.modules.update({
        "mcp": root,
        "mcp.client": client,
        "mcp.client.stdio": stdio,
        "mcp.server": server,
        "mcp.server.fastmcp": fastmcp,
    })
