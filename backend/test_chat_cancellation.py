import asyncio
import unittest
import uuid
from unittest.mock import patch

from app import main


class ChatCancellationTests(unittest.IsolatedAsyncioTestCase):
    async def test_stop_endpoint_cancels_and_cleans_up_active_chat_task(self):
        request_id = str(uuid.uuid4())
        started = asyncio.Event()

        async def blocked_chat(session_id, message, model):
            started.set()
            await asyncio.Event().wait()

        request = main.ChatRequest(
            session_id="session-1",
            message="A long question",
            request_id=request_id,
        )
        with patch.object(main, "run_chat", side_effect=blocked_chat):
            chat_task = asyncio.create_task(main.chat(request))
            try:
                await started.wait()
                result = await main.stop_chat(request_id)

                self.assertEqual(result, {"stopped": True})
                self.assertEqual(await chat_task, {"cancelled": True})
                self.assertNotIn(request_id, main.active_chat_tasks)
            finally:
                if not chat_task.done():
                    chat_task.cancel()
                    await asyncio.gather(chat_task, return_exceptions=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
