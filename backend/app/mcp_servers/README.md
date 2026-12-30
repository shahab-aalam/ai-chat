# MCP servers

- Calculator: local arithmetic tool.
- Countries: REST Countries API v5 lookups.
- Repository Intelligence: local Git inspection and complete Git-backed remote branch comparisons.
- GitLab: GitLab.com's official MCP HTTP server for remote project, branch, file, commit, and merge-request operations.

The local Python servers use MCP stdio. The gateway starts only the server(s) selected for a request. GitLab MCP uses OAuth with the `mcp` scope and stores client metadata and tokens under ignored `backend/data`. Chat exposes only GitLab read tools; merge-request creation is called only after the user confirms the preview.

Git-backed remote branch comparison and selective generated-branch pushes use the configured Git credential helper independently of MCP OAuth. Neither comparison workflow modifies the compared source or target branches, and the app never merges a merge request.
