# Local MCP servers

- `calculator_server.py`: arithmetic tools.
- `countries_server.py`: country lookup through the configured REST Countries API v5 endpoint.
- `repository_server.py`: read-only local Git inspection plus configured remote GitHub fetch, branch listing, and full branch comparison. The separate FastAPI pull-request workflow can publish a selected-change branch only after explicit user confirmation.

Each server is launched as a separate Python process over MCP stdio by `MCPToolGateway`. The agent starts only the server(s) selected for the current user request.


Remote repository configuration is read from the backend process environment (`GIT_REMOTE_URL`, `GIT_CACHE_DIR`). Authenticate Git with GitHub CLI on the Windows user account (`gh auth login`, then `gh auth setup-git`). To publish pull requests, that account must also have permission to push branches and create pull requests in the configured repository. The app stores no GitHub credentials. Pull requests are created from a generated branch based on the target branch; the selected source changes are applied to that branch, and the original source and target branches are not modified.
