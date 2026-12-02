import asyncio
import logging
import httpx
import chromadb
from .config import (OLLAMA_BASE_URL, EMBEDDING_MODEL, CHROMA_PATH, CHROMA_COLLECTION,
                    CHUNK_SIZE, CHUNK_OVERLAP, TOP_K, MIN_SIMILARITY)


logger = logging.getLogger(__name__)
_client = chromadb.HttpClient(
    host="127.0.0.1",
    port=8001
)

_collection = _client.get_or_create_collection(
    name=CHROMA_COLLECTION
)


def chunk_text(text: str):
    text = " ".join(text.split())
    if not text:
        return []
    chunks, start = [], 0
    while start < len(text):
        end = min(start + CHUNK_SIZE, len(text))
        chunks.append(text[start:end])
        if end == len(text):
            break
        start = max(0, end - CHUNK_OVERLAP)
    return chunks


async def embed(text: str):
    async with httpx.AsyncClient(timeout=120) as client:
        response = await client.post(f"{OLLAMA_BASE_URL}/api/embed",
                                     json={"model": EMBEDDING_MODEL, "input": text})
        response.raise_for_status()
        data = response.json()
        return data["embeddings"][0]
    


async def index_document(session_id: str, document_id: str, filename: str, text: str):
    logger.info(
        "RAG INDEX DEBUG | file=%s | text_type=%s | text_length=%s",
        filename,
        type(text).__name__,
        len(text) if isinstance(text, str) else "N/A"
    )

    logger.info("RAG INDEX DEBUG | text_preview=%r", text[:300] if isinstance(text, str) else text)

    chunks = chunk_text(text)

    logger.info("RAG INDEX DEBUG | generated_chunks=%d", len(chunks))

    if not chunks:
        raise ValueError(
            f"No readable text found in '{filename}'. "
            f"Received text length: {len(text) if isinstance(text, str) else 'invalid'}"
        )

    embeddings = []
    for chunk in chunks:
        embeddings.append(await embed(chunk))

    ids = [f"{document_id}_{i}" for i in range(len(chunks))]

    logger.info(
    "CHROMA INSERT START | collection=%s | chunks=%d",
    _collection.name,
    len(chunks)
    )

    try:
        await asyncio.to_thread(
            _collection.add,
            ids=ids,
            documents=chunks,
            embeddings=embeddings,
            metadatas=[
                {
                    "session_id": session_id,
                    "document_id": document_id,
                    "filename": filename,
                    "chunk_index": i
                }
                for i in range(len(chunks))
            ],
        )

        logger.info(
            "CHROMA INSERT SUCCESS | file=%s | chunks=%d",
            filename,
            len(chunks)
        )
        return len(chunks)

    except Exception:
        logger.exception(
            "CHROMA INSERT FAILED | file=%s",
            filename
        )
        raise



async def retrieve(session_id: str, question: str):
    count = await asyncio.to_thread(_collection.count)
    if count == 0:
        return []
    query_embedding = await embed(question)
    result = await asyncio.to_thread(
        _collection.query,
        query_embeddings=[query_embedding],
        n_results=min(TOP_K, count),
        where={"session_id": session_id},
        include=["documents", "metadatas", "distances"],
    )
    matches = []
    documents = (result.get("documents") or [[]])[0]
    metadatas = (result.get("metadatas") or [[]])[0]
    distances = (result.get("distances") or [[]])[0]
    for doc, meta, distance in zip(documents, metadatas, distances):
        # Convert the collection's default L2 distance to a conservative relevance score.
        score = 1.0 / (1.0 + float(distance))
        if score >= MIN_SIMILARITY:
            matches.append({"text": doc, "filename": meta["filename"], "score": score,
                            "chunk_index": meta["chunk_index"]})
    logger.info("RAG RETRIEVAL | session=%s candidates=%d selected=%d",
                session_id, len(documents), len(matches))
    return matches


def delete_document(document_id: str):
    _collection.delete(where={"document_id": document_id})
