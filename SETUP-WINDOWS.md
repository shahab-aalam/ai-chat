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
- Repository inspection is read-only. The GitHub pull-request workflow can publish a generated branch and open a PR only after explicit user confirmation.
- General questions do not start MCP processes.
- The project does not include Brave Search or require a Brave API key.
- Live RAG/LLM validation requires Ollama running with both configured models available.

## Remote GitHub repository integration (first version: one private repository)

This feature uses Git for Windows to clone/fetch one configured GitHub repository. It does not use your Google password, store a GitHub token in the project, or ask the LLM to recreate the Git diff. If you use Google to sign in to GitHub, continue using that same GitHub account in the browser authentication flow below.

### Information required from GitHub

You need only the following repository information:

1. **GitHub host:** `github.com` (GitHub Enterprise hosts are not supported by this first version).
2. **Owner or organization:** the GitHub username or organization that owns the repository.
3. **Repository name:** the exact repository name.
4. **HTTPS clone URL:** for example, `https://github.com/OWNER/REPOSITORY.git`. Do not append a password, token, or other credential.
5. **Repository permission:** read access is enough to compare branches. Creating a pull request also requires permission to push a branch and create pull requests in the repository.
6. **Two branch names at comparison time:** source branch A and target branch B, for example `feature/hydraulics` and `develop`. These names are entered in the chat prompt; they are not secrets and do not need to be stored in `.env`.

You do **not** need to provide a Google OAuth client ID, Google client secret, GitHub OAuth app client secret, or a Personal Access Token for the recommended local POC setup.

### 1. Install and authenticate GitHub CLI

Install GitHub CLI from https://cli.github.com/ and confirm Git for Windows is on PATH:

```powershell
git --version
gh --version
```

Authenticate interactively:

```powershell
gh auth login
```

Choose `GitHub.com`, choose `HTTPS`, answer `Yes` to authenticating Git with GitHub credentials, then choose `Login with a web browser`. Complete the browser flow with the GitHub account that has access to the repository. If your organization enforces SAML SSO, authorize the account/token for that organization when GitHub prompts you.

Configure Git to use GitHub CLI as its credential helper and verify:

```powershell
gh auth setup-git
gh auth status
```

Test private repository access (replace the example URL):

```powershell
git ls-remote https://github.com/OWNER/REPOSITORY.git
```

The command should print refs and commit hashes. If it reports authentication or permission errors, resolve those before starting FastAPI. Do not paste credentials or tokens into chat or source files.

### 2. Configure backend/.env

Add these values to the existing `backend/.env`; preserve your other working settings and your existing REST Countries key locally:

```ini
GIT_REMOTE_URL=https://github.com/OWNER/REPOSITORY.git
GIT_CACHE_DIR=./git-cache
```

`GIT_CACHE_DIR` is relative to the backend folder. Explicit fetches and branch comparisons use `backend/git-cache/github-remote.git`; the cache is initialized on first use. Explicit fetches update all branches, while comparisons fetch only the two named branches. Listing branch names uses `git ls-remote` and does not download repository history. The cache is ignored by Git and can be deleted to start fresh. The server is read-only: it fetches objects but does not push, commit, checkout, merge, or modify remote branches.

If a previous clone left only the standard empty Git directory scaffold, the server initializes that scaffold and retries the fetch. If the destination contains any other files or folders and is not a valid bare repository, move it aside or set `GIT_CACHE_DIR` to a new empty directory. The server preserves that content and will not delete or overwrite it.

Remote comparisons log `REMOTE COMPARE START`, fetch timing, changed-file count, per-file progress, and a failure phase to the backend terminal. These diagnostics do not include the repository URL or source contents. If a comparison stalls, capture the lines beginning with `REMOTE COMPARE START` through the latest `REMOTE ...` message.

Do not put a username, password, or token in `GIT_REMOTE_URL`. Git uses the Windows Git Credential Manager / configured Git credential helper from your authenticated session.

### 3. Restart backend and discover tools

Stop and restart FastAPI after editing `.env`:

```powershell
cd path\to\project\backend
.\.venv\Scripts\Activate.ps1
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --log-level info
```

Open `http://127.0.0.1:8000/api/mcp/tools`. The Repository server should now advertise `fetch_remote_repository`, `list_remote_branches`, and `compare_remote_branches` in addition to the existing local Git tools. This discovery endpoint starts all MCP servers; normal chat routing still starts only the selected server.

### 4. Run a remote comparison

Create a chat and ask a question with the actual branch names, for example:

> Compare remote GitHub branches `feature/hydraulics` (source A) and `develop` (target B). Show every changed file, source-only commits, complete code differences, old and new line numbers, file sizes and blob SHAs. For image/binary files show metadata only. Do not omit files; clearly flag any file whose diff cannot be displayed.

The first request clones the remote repository and fetches branches; later requests fetch updates. The Angular response includes a structured comparison panel. Green lines are additions in source A relative to target B; red lines are removals from target B. Binary files are displayed as metadata, not as code.

### 5. Prepare a selective pull request in chat

After a comparison, choose **Choose changes** in the comparison panel. Select complete files or individual hunks in modified text files, enter a title and optional description, and choose whether the PR should be a draft. The selections and draft are saved with the chat session.

Choose **Preview selected changes** to apply the selected patch to a temporary checkout of the target commit. Review the resulting file list and change counts, then check the authorization box and choose **Confirm and create pull request**. The backend rechecks that both branches still match the comparison, creates a new branch from the target branch, pushes that branch, and opens a GitHub pull request. The source and target branches are not modified; this app does not merge the PR. Binary or truncated diffs cannot be selected, and a branch change requires a fresh comparison.

### 6. Test remote Git functionality

```powershell
cd path\to\project\backend
.\.venv\Scripts\Activate.ps1
python -m unittest test_remote_repository -v
python -m unittest discover -v
python test_mcp_servers.py
```

`test_remote_repository.py` creates a temporary local bare Git remote and tests fetch, branch listing, commit comparison, text diffs, line numbers, added files, binary files, invalid URLs, and branch-name validation. It does not require GitHub credentials or network access. `test_mcp_servers.py` separately checks actual MCP stdio discovery and calls; it requires the MCP SDK installed from `requirements.txt`.

`test_pr_workflow.py` uses a temporary bare Git remote and a mocked GitHub CLI response to verify selective hunk/file application, target-based previews, stale-branch rejection, explicit confirmation, persistence, and publishing without contacting GitHub.

### Comparison semantics and limits

- The diff direction is **target B → source A**. Green additions are present in A and absent from B; red deletions are present in B and absent from A.
- Commit comparison uses `git log --right-only --cherry-pick` to exclude patch-equivalent commits where Git can identify them. A snapshot difference is not automatically proof that an entire commit is unmerged.
- Renames are represented as a deletion plus an addition in this first version.
- Binary files show status, extension, byte size and Git blob SHA; binary content is not rendered.
- The structured comparison is stored as assistant-message metadata in SQLite, including a backward-compatible schema migration, so the diff panel is restored when reopening the chat.
- Per-file diffs are limited to 2 MB and the overall diff payload to 20 MB. If a safety limit is reached, the result explicitly marks the affected diff as truncated and `complete` becomes false; it is never silently described as complete.
- The first version supports one GitHub.com repository configured in `.env`. Multiple repositories, GitHub Enterprise and GitHub App installation authentication are future extensions.
