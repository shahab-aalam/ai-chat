# Local MCP servers

- `calculator_server.py`: arithmetic tools.
- `countries_server.py`: country lookup through the configured REST Countries API v5 endpoint.
- `repository_server.py`: read-only local Git inspection (including latest commit and staged, unstaged, and untracked file listing) plus configured remote GitHub fetch, branch listing, and full branch comparison.

Each server is launched as a separate Python process over MCP stdio by `MCPToolGateway`. The agent starts only the server(s) selected for the current user request.


Remote repository configuration is read from the backend process environment (`GIT_REMOTE_URL`, `GIT_CACHE_DIR`). Authenticate Git with GitHub CLI on the Windows user account (`gh auth login`, then `gh auth setup-git`). The first release supports one GitHub.com repository and does not store credentials in this application.
