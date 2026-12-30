# Windows setup

## Prerequisites

- Python 3.12 x64
- Git for Windows (`git --version` must work in PowerShell)
- Ollama for Windows
- Node.js and npm for Angular

## Models

```powershell
ollama pull llama3.2:latest
ollama pull nomic-embed-text
ollama list
```

Keep `llama3.2:latest` as the chat model.

## Backend

```powershell
cd path\to\project\backend
py -3.12 -m venv .venv
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

Edit `.env`, keeping the existing REST Countries API key and setting the repository root:

```ini
REST_COUNTRIES_API_KEY=your-existing-rest-countries-api-key
GIT_REPOSITORY_ROOT=..
```

Relative repository paths resolve from the backend directory. The selected folder must already be a Git repository. Verify it with `git -C .. rev-parse --show-toplevel`. Use an absolute path to point at a different local Git repository if this POC folder is not tracked by Git.

Start FastAPI:

```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --log-level info
```

Check `http://127.0.0.1:8000/health`, `http://127.0.0.1:8000/docs`, and `http://127.0.0.1:8000/api/mcp/tools`.

## Frontend

In another PowerShell terminal:

```powershell
cd path\to\project\frontend
npm install
npm start
```

Open http://localhost:4200.

## Test commands

```powershell
cd path\to\project\backend
.\.venv\Scripts\Activate.ps1
python -m unittest test_routing -v
python -m unittest test_repository_server -v
python -m unittest test_remote_repository -v
python -m unittest test_database_metadata -v
python -m unittest test_agent_traceability -v
python test_mcp_servers.py
python -m unittest discover -v
```

`test_mcp_servers.py` starts the three local MCP servers through stdio. It uses a temporary Git repository for the repository integration tests and does not modify your configured project. It checks country tool discovery but does not call the external country API.

## Traceability demonstration

1. Start a chat and upload a `.txt` or `.md` requirements/specification file.
2. Ask: `Does our current implementation satisfy the authentication requirements in the uploaded document? Show evidence for each requirement.`
3. Verify the answer references both the RAG document filename/chunk and actual repository files/line numbers.
4. Inspect the FastAPI log for `CROSS-SOURCE TRACEABILITY`, `RAG CONTEXT PICKED`, `MCP DISCOVERY`, and `MCP CALL` entries.

## Notes

- Calculator and Countries MCP remain separate servers.
- Countries still uses `https://api.restcountries.com/countries/v5` and your existing `.env` key.
- Repository inspection is read-only. Both GitLab merge-request workflows require explicit confirmation; selective MRs publish a generated branch, while full-branch MRs use the existing source branch. Neither modifies the compared branches or merges the MR.
- General questions do not start MCP processes.
- The project does not include Brave Search or require a Brave API key.
- Live RAG/LLM validation requires Ollama running with both configured models available.

## GitLab.com MCP setup

The app connects to GitLab's official MCP endpoint at `https://gitlab.com/api/v4/mcp` over HTTP. On first GitLab use, it opens a browser and completes GitLab OAuth using the `mcp` scope. The group-level **Allow connection to GitLab** option must be enabled. OAuth credentials and registered-client metadata are stored under `backend/data/gitlab_mcp_oauth.json`, which is ignored by Git; do not share or commit that file. No GitLab token should be pasted into chat or added to `.env`.

The GitLab project path is taken from `GIT_REMOTE_URL`. The gateway restricts MCP project arguments to that one project and exposes only read tools to chat. Merge-request creation is available only through the confirmed publishing workflow. GitLab project permissions still apply to the authenticated user. Git fetch and selective-branch push use Git for Windows' configured credential helper, separately from MCP OAuth.

### Configure the project and Git credentials

1. Use the HTTPS or SSH clone URL for the single GitLab.com project, for example `https://gitlab.com/GROUP/SUBGROUP/PROJECT.git`. Do not put credentials in the URL.
2. Sign in to GitLab in a browser account that can read the project and create merge requests. Confirm the top-level group has **Settings → General → Permissions and group features → MCP client access → Allow connection to GitLab** enabled.
3. Configure `backend/.env` and preserve existing model/country settings:

   ```ini
   GIT_REMOTE_URL=https://gitlab.com/GROUP/SUBGROUP/PROJECT.git
   GIT_CACHE_DIR=./git-cache
   GITLAB_OAUTH_TOKEN_PATH=./data/gitlab_mcp_oauth.json
   GITLAB_OAUTH_CALLBACK_PORT=8765
   GITLAB_OAUTH_TIMEOUT=300
   ```

   `GIT_CACHE_DIR` is relative to the backend folder. The `gitlab-remote.git` cache is initialized when a branch comparison is requested and fetches only the named branches. The cache is ignored by Git. The app preserves any unexpected existing cache contents and reports an error instead of deleting them.

4. Configure Git for the same project access. On Windows, use Git Credential Manager or your existing SSH key. Verify Git can see the remote refs:

   ```powershell
   git --version
   git ls-remote https://gitlab.com/GROUP/SUBGROUP/PROJECT.git
   ```

   Resolve authentication/permission errors before using branch comparisons. The selective workflow pushes a generated branch, so the Git credential must also permit pushing that branch. Do not embed a token in `GIT_REMOTE_URL`.

### Authorize GitLab MCP

Restart FastAPI after editing `.env`:

```powershell
cd path\to\project\backend
.\.venv\Scripts\Activate.ps1
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --log-level info
```

Ask a GitLab repository question or open `http://127.0.0.1:8000/api/mcp/tools`. On first use, the backend opens the system browser. Sign in and approve the OAuth authorization; the browser redirects to `http://127.0.0.1:8765/oauth/callback`. Keep the backend running and allow that local callback port. If it is already in use, set `GITLAB_OAUTH_CALLBACK_PORT` to a free port, then restart.

The tool discovery endpoint starts all servers and may trigger this initial authorization. Normal chat starts only the selected MCP server. The `gitlab` tools are remote GitLab tools; `repository` contains local Git operations and the Git-backed remote comparison.

### Compare remote branches

Ask with the actual GitLab branch names, for example:

> Compare remote GitLab branches `feature/hydraulics` (source A) and `develop` (target B). Show every changed file, source-only commits, complete code differences, old and new line numbers, file sizes and blob SHAs. For image/binary files show metadata only. Clearly flag any diff that cannot be displayed.

Exact branch comparison uses Git and the configured credential helper. Green lines are additions in source A relative to target B; red lines are removals from target B. Binary files are shown as metadata, not code.

### Create a merge request

After a comparison, select **Choose changes** to select whole files or individual text-diff hunks. Enter an MR title and description, choose draft if desired, preview, review the exact result, check the authorization box, and confirm. The backend rechecks branch SHAs, creates a generated branch from the target, pushes it using Git credentials, then creates the MR through GitLab MCP.

Alternatively, choose **Create MR from `<source>` to `<target>`** for the full branch comparison. Review and confirm the preview; the source branch must already be pushed. GitLab MCP creates the MR and this mode does not push or modify either compared branch. Neither workflow merges the MR. If creation fails after the selective branch push, check GitLab for an existing MR before retrying.

### Test remote Git functionality

```powershell
cd path\to\project\backend
.\.venv\Scripts\Activate.ps1
python -m unittest test_remote_repository -v
python -m unittest discover -v
python test_mcp_servers.py
```

`test_remote_repository.py` creates a temporary local bare Git remote and tests comparison fetching, text diffs, line numbers, added files, binary files, invalid URLs, and branch-name validation. It does not require GitLab credentials or network access. `test_mcp_servers.py` separately checks local MCP stdio discovery and calls; it requires the MCP SDK installed from `requirements.txt`.

`test_pr_workflow.py` uses a temporary bare Git remote and mocked GitLab MCP responses to verify selective hunk/file publishing, full-branch head/base selection, target-based previews, stale-branch rejection, explicit confirmation, persistence, and publishing without contacting GitLab.

### Comparison semantics and limits

- The diff direction is **target B → source A**. Green additions are present in A and absent from B; red deletions are present in B and absent from A.
- Commit comparison uses `git log --right-only --cherry-pick` to exclude patch-equivalent commits where Git can identify them. A snapshot difference is not automatically proof that an entire commit is unmerged.
- Renames are represented as a deletion plus an addition in this first version.
- Binary files show status, extension, byte size and Git blob SHA; binary content is not rendered.
- The structured comparison is stored as assistant-message metadata in SQLite, including a backward-compatible schema migration, so the diff panel is restored when reopening the chat.
- Per-file diffs are limited to 2 MB and the overall diff payload to 20 MB. If a safety limit is reached, the result explicitly marks the affected diff as truncated and `complete` becomes false; it is never silently described as complete.
- The first version supports one GitLab.com project configured in `.env`. Multiple projects and self-managed GitLab instances are not supported.
