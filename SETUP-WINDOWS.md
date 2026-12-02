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
- Repository MCP is read-only and confines file reads to `GIT_REPOSITORY_ROOT`.
- General questions do not start MCP processes.
- The project does not include Brave Search or require a Brave API key.
- Live RAG/LLM validation requires Ollama running with both configured models available.
