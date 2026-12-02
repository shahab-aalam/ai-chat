# Local MCP servers

- `calculator_server.py`: arithmetic tools.
- `countries_server.py`: country lookup through the configured REST Countries API v5 endpoint.
- `repository_server.py`: read-only Git repository intelligence for requirement-to-code traceability.

Each server is launched as a separate Python process over MCP stdio by `MCPToolGateway`. The agent starts only the server(s) selected for the current user request.
