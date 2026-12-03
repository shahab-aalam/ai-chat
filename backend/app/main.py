import logging
import uuid
from pathlib import Path
from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from .config import CORS_ORIGINS, UPLOAD_DIR
from .database import (
    init_db, create_session, list_sessions, get_session,
    delete_session, add_document, get_document, delete_document_record
)
from .rag import index_document, delete_document
from .agent import run_chat
from .mcp_client import MCPToolGateway

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
                    datefmt="%H:%M:%S", force=True)
logger = logging.getLogger(__name__)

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

@app.get("/health")
def health():
    return {"status": "ok"}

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
    try:
        return await run_chat(request.session_id, request.message)
    except ValueError as exc:
        raise HTTPException(404, str(exc))
    except Exception as exc:
        logger.exception("Chat request failed")
        raise HTTPException(500, str(exc))

@app.get("/api/mcp/tools")
async def discover_mcp_tools():
    try:
        async with MCPToolGateway() as gateway:
            output = {}
            for server in ("calculator", "countries", "repository"):
                output[server] = []
            for public_name, (server, original) in gateway.tool_routes.items():
                output[server].append({"model_tool_name": public_name, "mcp_tool_name": original})
            return output
    except Exception as exc:
        logger.exception("MCP discovery failed")
        raise HTTPException(500, str(exc))
