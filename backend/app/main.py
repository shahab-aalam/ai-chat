import asyncio
import logging
import uuid
from pathlib import Path

import httpx
from starlette.concurrency import run_in_threadpool
from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from .config import CORS_ORIGINS, OLLAMA_BASE_URL, CHAT_MODEL, UPLOAD_DIR
from .database import (
    init_db, create_session, list_sessions, get_session,
    delete_session, add_document, get_document, delete_document_record,
    list_pr_workflows, get_setting, set_setting
)
from .rag import index_document, delete_document
from .agent import run_chat
from .mcp_client import MCPToolGateway
from . import pr_workflow
from .mcp_servers.repository_server import compare_remote_branches

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
                    datefmt="%H:%M:%S", force=True)
logger = logging.getLogger(__name__)
active_chat_tasks: dict[str, asyncio.Task] = {}

app = FastAPI(title="Llama 3.2 RAG + MCP Repository Traceability POC", version="1.4.0")
app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS,
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

@app.on_event("startup")
def startup():
    init_db()
    logger.info("Application started. SQLite and ChromaDB initialized.")

class ChatRequest(BaseModel):
    session_id: str
    message: str
    request_id: str | None = None
    model: str | None = None

class PullRequestStart(BaseModel):
    source_branch: str
    target_branch: str

class PullRequestSelection(BaseModel):
    selection: dict
    title: str
    body: str = ""
    draft: bool = False

class PullRequestConfirmation(BaseModel):
    confirmed: bool

class ThemePreference(BaseModel):
    dark_theme: bool

@app.get("/health")
def health():
    return {"status": "ok"}

async def _fetch_ollama_models() -> list[str]:
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(f"{OLLAMA_BASE_URL}/api/tags")
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.exception("Could not retrieve installed Ollama models")
        raise HTTPException(502, "Could not retrieve installed models from Ollama.") from exc

    raw_models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(raw_models, list):
        raise HTTPException(502, "Ollama returned an invalid installed-model list.")
    return sorted({
        model["name"]
        for model in raw_models
        if isinstance(model, dict) and isinstance(model.get("name"), str)
    })

@app.get("/api/models")
async def available_models():
    return {"models": await _fetch_ollama_models(), "default_model": CHAT_MODEL}

@app.get("/api/settings/theme")
def get_theme_preference():
    saved_value = get_setting("dark_theme")
    return {"dark_theme": saved_value == "true" if saved_value is not None else True}

@app.put("/api/settings/theme")
def save_theme_preference(preference: ThemePreference):
    set_setting("dark_theme", str(preference.dark_theme).lower())
    return {"dark_theme": preference.dark_theme}

@app.get("/api/sessions")
def sessions():
    return list_sessions()

@app.post("/api/sessions")
def new_session():
    session_id = str(uuid.uuid4())
    create_session(session_id)
    return get_session(session_id)

@app.get("/api/sessions/{session_id}")
def session_detail(session_id: str):
    result = get_session(session_id)
    if not result:
        raise HTTPException(404, "Session not found")
    return result

@app.delete("/api/sessions/{session_id}")
def remove_session(session_id: str):
    session = get_session(session_id)
    if not session:
        raise HTTPException(404, "Session not found")
    for doc in session["documents"]:
        delete_document(doc["id"])
        target = UPLOAD_DIR / f"{doc['id']}_{doc['filename']}"
        target.unlink(missing_ok=True)
    delete_session(session_id)
    return {"deleted": True}

@app.get("/api/sessions/{session_id}/pull-requests/latest")
def latest_pull_request_workflow(session_id: str):
    if not get_session(session_id):
        raise HTTPException(404, "Session not found")
    workflows = list_pr_workflows(session_id)
    return workflows[-1] if workflows else None

@app.post("/api/sessions/{session_id}/pull-requests")
async def start_pull_request_workflow(session_id: str, request: PullRequestStart):
    if not get_session(session_id):
        raise HTTPException(404, "Session not found")
    try:
        comparison = await run_in_threadpool(
            compare_remote_branches, request.source_branch, request.target_branch
        )
        return pr_workflow.new_workflow(session_id, comparison)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:
        logger.exception("Could not start merge request workflow")
        raise HTTPException(500, str(exc))

@app.post("/api/sessions/{session_id}/pull-requests/full-branch")
async def start_full_branch_pull_request_workflow(
    session_id: str, request: PullRequestStart
):
    if not get_session(session_id):
        raise HTTPException(404, "Chat session not found")
    try:
        comparison = await run_in_threadpool(
            compare_remote_branches, request.source_branch, request.target_branch
        )
        return pr_workflow.new_full_branch_workflow(session_id, comparison)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:
        logger.exception("Could not start full-branch merge request workflow")
        raise HTTPException(500, str(exc))

@app.put("/api/sessions/{session_id}/pull-requests/{workflow_id}/selection")
def save_pull_request_selection(
    session_id: str, workflow_id: str, request: PullRequestSelection
):
    try:
        return pr_workflow.save_selection(session_id, workflow_id, request.model_dump())
    except ValueError as exc:
        status = 404 if "not found" in str(exc).lower() else 400
        raise HTTPException(status, str(exc))

@app.post("/api/sessions/{session_id}/pull-requests/{workflow_id}/preview")
def preview_pull_request(
    session_id: str, workflow_id: str, request: PullRequestSelection
):
    try:
        return pr_workflow.preview_workflow(session_id, workflow_id, request.model_dump())
    except ValueError as exc:
        status = 404 if "not found" in str(exc).lower() else 400
        raise HTTPException(status, str(exc))

@app.post("/api/sessions/{session_id}/pull-requests/{workflow_id}/create")
async def create_pull_request(
    session_id: str, workflow_id: str, request: PullRequestConfirmation
):
    try:
        return await run_in_threadpool(
            pr_workflow.create_pull_request,
            session_id,
            workflow_id,
            confirmed=request.confirmed,
        )
    except ValueError as exc:
        status = 404 if "not found" in str(exc).lower() else 400
        raise HTTPException(status, str(exc))
    except Exception as exc:
        logger.exception("Merge request publication failed | workflow=%s", workflow_id)
        raise HTTPException(502, str(exc))

@app.post("/api/sessions/{session_id}/pull-requests/{workflow_id}/cancel")
def cancel_pull_request_workflow(session_id: str, workflow_id: str):
    try:
        return pr_workflow.cancel_workflow(session_id, workflow_id)
    except ValueError as exc:
        status = 404 if "not found" in str(exc).lower() else 400
        raise HTTPException(status, str(exc))

@app.post("/api/sessions/{session_id}/documents")
async def upload_document(session_id: str, file: UploadFile = File(...)):
    if not get_session(session_id):
        raise HTTPException(404, "Session not found")
    if not file.filename or Path(file.filename).suffix.lower() not in {".txt", ".md"}:
        raise HTTPException(400, "Upload a .txt or .md file.")
    content = await file.read()
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(400, "File must be UTF-8 encoded.")
    document_id = str(uuid.uuid4())
    safe_name = Path(file.filename).name
    target = UPLOAD_DIR / f"{document_id}_{safe_name}"
    target.write_text(text, encoding="utf-8")
    try:
        count = await index_document(session_id, document_id, safe_name, text)
        add_document(session_id, document_id, safe_name)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return {"id": document_id, "document_id": document_id, "filename": safe_name, "chunks": count}

@app.delete("/api/sessions/{session_id}/documents/{document_id}")
def remove_document(session_id: str, document_id: str):
    session = get_session(session_id)
    if not session:
        raise HTTPException(404, "Session not found")
    doc = get_document(session_id, document_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    delete_document(document_id)
    target = UPLOAD_DIR / f"{doc['id']}_{doc['filename']}"
    target.unlink(missing_ok=True)
    delete_document_record(session_id, document_id)
    return {"deleted": True, "document_id": document_id}

@app.post("/api/chat")
async def chat(request: ChatRequest):
    request_id = request.request_id or str(uuid.uuid4())
    task = asyncio.current_task()
    if task is None:
        raise HTTPException(500, "Could not track the chat request.")
    if request_id in active_chat_tasks:
        raise HTTPException(409, "A chat request with this ID is already active.")
    active_chat_tasks[request_id] = task
    try:
        model = request.model if request.model is not None else CHAT_MODEL
        if request.model is not None:
            if model not in await _fetch_ollama_models():
                raise HTTPException(400, f"Model '{model}' is not installed in Ollama.")
        return await run_chat(request.session_id, request.message, model)
    except asyncio.CancelledError:
        logger.info("Chat request cancelled | session=%s request=%s",
                    request.session_id, request_id)
        return {"cancelled": True}
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(404, str(exc))
    except Exception as exc:
        logger.exception("Chat request failed")
        raise HTTPException(500, str(exc))
    finally:
        if active_chat_tasks.get(request_id) is task:
            del active_chat_tasks[request_id]

@app.post("/api/chat/{request_id}/stop")
async def stop_chat(request_id: str):
    task = active_chat_tasks.get(request_id)
    if task is None or task.done():
        return {"stopped": False}
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    return {"stopped": True}

@app.get("/api/mcp/tools")
async def discover_mcp_tools():
    try:
        async with MCPToolGateway() as gateway:
            output = {}
            for server in ("calculator", "countries", "repository", "gitlab"):
                output[server] = []
            for public_name, (server, original) in gateway.tool_routes.items():
                output[server].append({"model_tool_name": public_name, "mcp_tool_name": original})
            return output
    except Exception as exc:
        logger.exception("MCP discovery failed")
        raise HTTPException(500, str(exc))
