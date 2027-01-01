import unittest
import uuid
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from app import main


class ChatModelSelectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_models_endpoint_returns_installed_models_and_default(self):
        models = ["llama3.2:latest", "qwen2.5:latest"]
        with patch.object(main, "_fetch_ollama_models", new=AsyncMock(return_value=models)):
            result = await main.available_models()

        self.assertEqual(result, {"models": models, "default_model": main.CHAT_MODEL})

    async def test_chat_passes_selected_installed_model_to_agent(self):
        request = main.ChatRequest(
            session_id="session-1",
            message="Hello",
            request_id=str(uuid.uuid4()),
            model="qwen2.5:latest",
        )
        with patch.object(
            main, "_fetch_ollama_models", new=AsyncMock(return_value=["qwen2.5:latest"])
        ), patch.object(main, "run_chat", new=AsyncMock(return_value={"answer": "Hi"})) as run_chat:
            result = await main.chat(request)

        self.assertEqual(result, {"answer": "Hi"})
        run_chat.assert_awaited_once_with("session-1", "Hello", "qwen2.5:latest")

    async def test_chat_rejects_model_that_is_not_installed(self):
        request = main.ChatRequest(
            session_id="session-1",
            message="Hello",
            request_id=str(uuid.uuid4()),
            model="missing-model",
        )
        with patch.object(
            main, "_fetch_ollama_models", new=AsyncMock(return_value=["llama3.2:latest"])
        ), patch.object(main, "run_chat", new=AsyncMock()) as run_chat:
            with self.assertRaises(HTTPException) as raised:
                await main.chat(request)

        self.assertEqual(raised.exception.status_code, 400)
        run_chat.assert_not_awaited()

    async def test_chat_without_model_uses_configured_default(self):
        request = main.ChatRequest(
            session_id="session-1",
            message="Hello",
            request_id=str(uuid.uuid4()),
        )
        with patch.object(main, "run_chat", new=AsyncMock(return_value={"answer": "Hi"})) as run_chat:
            await main.chat(request)

        run_chat.assert_awaited_once_with("session-1", "Hello", main.CHAT_MODEL)


if __name__ == "__main__":
    unittest.main(verbosity=2)
