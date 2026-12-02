import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def path_setting(name: str, default: str) -> Path:
    value = Path(os.getenv(name, default))
    return value if value.is_absolute() else BASE_DIR / value


OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
CHAT_MODEL = os.getenv("CHAT_MODEL", "llama3.2:latest")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "nomic-embed-text")
OLLAMA_THINK = os.getenv("OLLAMA_THINK", "false").lower() == "true"
OLLAMA_TEMPERATURE = float(os.getenv("OLLAMA_TEMPERATURE", "0.2"))
CHROMA_PATH = path_setting("CHROMA_PATH", "./chroma_db")
CHROMA_COLLECTION = os.getenv("CHROMA_COLLECTION", "rag_documents")
SQLITE_PATH = path_setting("SQLITE_PATH", "./data/rag_chat.db")
UPLOAD_DIR = path_setting("UPLOAD_DIR", "./uploads")
CHUNK_SIZE = int(os.getenv("CHUNK_SIZE", "800"))
CHUNK_OVERLAP = int(os.getenv("CHUNK_OVERLAP", "120"))
TOP_K = int(os.getenv("TOP_K", "4"))
MIN_SIMILARITY = float(os.getenv("MIN_SIMILARITY", "0.35"))
MAX_TOOL_ITERATIONS = int(os.getenv("MAX_TOOL_ITERATIONS", "5"))
REST_COUNTRIES_API_URL = os.getenv("REST_COUNTRIES_API_URL", "https://api.restcountries.com/countries/v5")
REST_COUNTRIES_API_KEY = os.getenv("REST_COUNTRIES_API_KEY", "rc_live_e893fc385e7942e2adb5e39676453f49")
GIT_REPOSITORY_ROOT = path_setting("GIT_REPOSITORY_ROOT", "D:\\LMKR\\AI\\test_git\\repository_server")
CORS_ORIGINS = [x.strip() for x in os.getenv("CORS_ORIGINS", "http://localhost:4200").split(",") if x.strip()]

for directory in (CHROMA_PATH, SQLITE_PATH.parent, UPLOAD_DIR):
    directory.mkdir(parents=True, exist_ok=True)
