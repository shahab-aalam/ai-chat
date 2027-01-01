# Llama 3.2 + RAG + MCP: Requirement-to-Code Traceability POC

A Windows-friendly learning project containing:
- Angular 16 frontend
- FastAPI backend
- User-selectable chat model from locally installed Ollama models (defaults to `llama3.2:latest`)
- Ollama `nomic-embed-text` embeddings
- ChromaDB persistent vector storage
- SQLite chat/session/message storage
- Three local MCP servers: Calculator, Countries, and local Repository Intelligence
- GitLab.com's official MCP server for remote repository and merge-request operations
- Dynamic MCP tool discovery and execution through the MCP protocol
- No LangChain and no Brave Search dependency

## Main demonstration: documentation and Git repository collaborate

Upload an internal requirements/specification document into the existing RAG chat. Then ask:

> Does our current implementation satisfy the authentication requirements in the uploaded document? Show evidence for each requirement.

The agent performs two complementary operations:
1. RAG retrieves relevant requirements and retains the source filename and chunk number.
2. Repository Intelligence MCP inspects the configured Git repository, searches tracked source code, reads matching files, and can inspect file history or compare branches.
3. Llama 3.2 correlates the requirements with code evidence and reports `implemented`, `not found`, or `needs manual verification` with document and code references.

A missing search match is not proof that a feature does not exist. The agent is instructed to qualify findings and inspect relevant files before making a conclusion.

## Architecture

```text
Angular UI
   |
FastAPI + Llama 3.2 agent
   |-- SQLite: sessions, messages, document metadata
   |-- ChromaDB: uploaded-document retrieval
   |-- Ollama: chat + embeddings
   `-- MCP client (local stdio / GitLab HTTP, starts only selected server)
       |-- Calculator MCP: arithmetic
       |-- Countries MCP: REST Countries API v5
       |-- Repository Intelligence MCP: local Git/source inspection and exact diff generation
       `-- Official GitLab MCP: remote repository, branch, commit, file, and merge-request operations
```

## Repository MCP tools

- `get_repository_status`: branch, HEAD, and working-tree status
- `search_code`: literal search across tracked repository files
- `read_repository_file`: bounded, line-numbered UTF-8 file reading
- `get_file_history`: recent commits for a file
- `compare_branches`: changed files and diff statistics between refs
- `compare_remote_branches`: complete Git-backed remote diff retained for exact hunk selection

The repository server is deliberately read-only. It does not stage, commit, checkout, reset, or modify files. File reads are constrained to the configured repository root; large files and overly broad requests are bounded.

## Requirements

- Windows 10/11
- Python 3.12 x64
- Git for Windows available on PATH
- GitLab.com account access to the configured project
- Ollama installed and running
- Node.js/npm for Angular
- Existing REST Countries API key for live country lookups

## Quick start

1. Confirm models (keep the existing model):
   ```powershell
   ollama pull llama3.2:latest
   ollama pull nomic-embed-text
   ollama list
   ```
2. Prepare backend:
   ```powershell
   cd backend
   py -3.12 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install --upgrade pip
   pip install -r requirements.txt
   if (!(Test-Path .env)) { Copy-Item .env.example .env }
   ```
3. Configure `backend/.env`. Preserve your existing country API key and other working values. Set the repository path to the Git repository you want the MCP server to inspect:
   ```ini
   REST_COUNTRIES_API_KEY=your-existing-rest-countries-key
   GIT_REPOSITORY_ROOT=..
   ```
   `..` means the root of this POC project when resolved from `backend`; that folder must already be a Git repository. If your actual application is in another repository, set an absolute path, for example `GIT_REPOSITORY_ROOT=D:\\LMKR\\YourProject`. Verify the selected folder with `git -C .. rev-parse --show-toplevel` (adjust the path if needed).
4. Start FastAPI:
   ```powershell
   python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --log-level info
   ```
5. Start Angular in another terminal:
   ```powershell
   cd frontend
   npm install
   npm start
   ```
6. Open http://localhost:4200

MCP subprocesses start on demand. General questions do not start any MCP server. Requirement-to-code traceability questions start only Repository Intelligence MCP. Country and calculation requests start their corresponding local servers.

## Demonstration sequence

1. `Explain MCP in simple words.` -> Llama only; no MCP server.
2. `Calculate 125 multiplied by 8.` -> Calculator MCP.
3. `What is the capital and population of Japan?` -> Countries MCP -> REST Countries API v5.
4. Upload a requirements document describing authentication behavior.
5. `Does our current implementation satisfy the authentication requirements in the uploaded document? Show evidence for each requirement.` -> ChromaDB RAG + Repository Intelligence MCP.
6. `Show the recent Git history for the authentication service.` -> Repository Intelligence MCP.
7. `Compare main with feature/auth-refresh.` -> Repository Intelligence MCP, if both refs exist.

## Tests

Run the deterministic routing tests:
```powershell
python -m unittest test_routing -v
```

Run local and remote repository unit tests (create temporary Git repositories and do not touch your project or require GitLab credentials):
```powershell
python -m unittest test_repository_server -v
python -m unittest test_remote_repository -v
python -m unittest test_pr_workflow -v
```

`test_pr_workflow.py` simulates publication to a temporary bare remote and mocks GitLab MCP responses. It verifies selected-hunk and whole-file behavior without contacting GitLab.

Run SQLite metadata and backward-compatible migration tests:
```powershell
python -m unittest test_database_metadata -v
```

Run agent orchestration tests (mocks Ollama and MCP, verifies RAG + Git are both selected for traceability and generic questions do not start MCP):
```powershell
python -m unittest test_agent_traceability -v
```

Run actual MCP stdio integration tests (starts the Calculator, Countries, and Repository MCP subprocesses; performs calculator calls and repository status/search/read against a temporary Git repo):
```powershell
python test_mcp_servers.py
```

Run all automated tests:
```powershell
python -m unittest discover -v
python test_mcp_servers.py
```

The integration test verifies Countries tool discovery but does not make a live REST Countries API call. Live country lookup still depends on your existing API key. Full LLM/RAG end-to-end behavior must be verified with your local Ollama models and a real uploaded requirements document.

## Logs and evidence

Backend logs include routing decisions, RAG chunk filenames/indices/scores, discovered MCP tools, individual tool calls, and elapsed time. The API response includes `sources`, `tools_used`, `mcp_servers_used`, and `available_tool_servers`; the Angular status line displays the actual sources and tools used.

## Storage

- `backend/data/rag_chat.db`: SQLite sessions/messages/document metadata
- `backend/chroma_db`: ChromaDB vectors
- `backend/uploads`: uploaded originals
- `backend/.env`: local configuration and API keys

## Safety and limitations

This is a local learning POC, not a production deployment. Repository inspection is read-only; both GitLab merge-request workflows require explicit user confirmation. Selective MRs publish only to a generated branch, while full-branch MRs use the existing source branch as the MR head. Neither workflow modifies the compared branches or merges the MR. Code and document contents are untrusted input. Do not expose the service publicly without authentication, authorization, audit controls, process supervision, and stronger repository allowlisting. LLM-generated compliance assessments require human review; search absence alone must never be reported as definitive proof of non-implementation.

## GitLab MCP and branch comparison

Remote GitLab API reads and merge-request creation use GitLab.com's official MCP endpoint over HTTP. The first authorization opens a browser and uses OAuth with the `mcp` scope. OAuth client metadata and tokens are stored in the ignored `backend/data` directory; do not share the token file. Group-level MCP access must be enabled. See [SETUP-WINDOWS.md](SETUP-WINDOWS.md#gitlabcom-mcp-setup) for setup details.

The configured project is derived from `GIT_REMOTE_URL`, and GitLab MCP calls are scoped to that single GitLab.com project. Chat receives read-only GitLab MCP tools. MR creation is invoked only by the explicitly confirmed publishing workflow. GitLab project permissions still apply to the authenticated user. Git fetch and selective-branch push use the configured Git credential helper independently of MCP OAuth.

The local Repository Intelligence MCP remains responsible for local working-tree functions: status, uncommitted files, local branch comparison, tracked-code search, local file reads, and local file history. Its remote branch-list and whole-repository fetch tools have been removed.

`compare_remote_branches` remains Git-backed because the structured diff (including hunk line numbers and binary metadata) is required by the comparison panel and selective-hunk workflow. It fetches only the requested branches and uses the configured Git credential helper.

The Angular chat renders the structured Git diff directly. Llama 3.2 receives only a compact summary, not the complete patch, so it cannot silently rewrite or omit diff lines. The backend returns the full structured diff separately as `git_comparison`, and persists it as message metadata in SQLite so reopening the chat restores the diff panel.

This feature supports one GitLab.com project, with a 2 MB per-file / 20 MB total diff payload limit. A result with a truncated file is explicitly marked incomplete. Renames are shown as a deleted path plus an added path.

The Angular chat renders the structured Git diff directly. Llama 3.2 receives only a compact summary, not the complete patch, so it cannot silently rewrite or omit diff lines. The backend returns the full structured diff separately as `git_comparison`, and persists it as message metadata in SQLite so reopening the chat restores the diff panel.

This first version supports one GitLab.com remote and a 2 MB per-file / 20 MB total diff payload limit. A result with a truncated file is explicitly marked incomplete. Renames are currently shown as a deleted path plus an added path.

After a comparison, users can choose **Choose changes** to select whole files or individual hunks, preview the exact result against the target branch, and explicitly confirm. The backend creates a generated branch from the target commit, applies only the selected changes, pushes it, and opens a merge request through GitLab MCP.

Users can instead choose **Create MR from `<source>` to `<target>`** to open a full-branch MR. After preview and explicit confirmation, the backend uses the existing source branch as the MR head and the target branch as the base; it does not create or push a generated branch. Both modes are persisted with the chat session and recheck the compared branch SHAs before publishing. GitLab MCP creates the MR; Git push uses the configured Git credential helper. Neither mode merges the MR. Selective MRs require complete diffs for selected files; full-branch MRs require a complete branch comparison.
