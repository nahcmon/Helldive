"""Schedule a streamed utterance independently of the visual model lane."""

import asyncio
from base64 import b64encode
from io import BytesIO
from time import perf_counter
import wave


class VoiceTurn:
    def __init__(self, engine, on_partial):
        self.engine = engine
        self.on_partial = on_partial
        self.queue = asyncio.Queue(maxsize=64)
        self.pcm = bytearray()
        self.finished_at = None
        self.task = asyncio.create_task(self._run())

    def feed(self, chunk):
        if self.finished_at is not None or len(chunk) != 2560 or len(self.pcm) >= 576_000:
            return
        self.pcm.extend(chunk)
        if not self.task.done():
            try:
                self.queue.put_nowait(chunk)
            except asyncio.QueueFull:
                self.task.cancel()

    def end(self):
        self.finished_at = perf_counter()
        if not self.task.done():
            try:
                self.queue.put_nowait(None)
            except asyncio.QueueFull:
                self.task.cancel()

    def fallback_wav(self):
        sample = BytesIO()
        with wave.open(sample, "wb") as file:
            file.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            file.writeframes(self.pcm)
        return b64encode(sample.getvalue()).decode("ascii")

    async def _run(self):
        async with await self.engine.realtime() as socket:
            hello = await socket.receive_json(timeout=8)
            if hello["type"] != "session.created":
                raise RuntimeError("The engine did not open a streaming audio session.")
            await socket.send_json({
                "type": "session.update",
                "session": {"type": "transcription", "max_output_tokens": 112},
            })
            update = await socket.receive_json(timeout=8)
            if update["type"] != "session.updated":
                raise RuntimeError("The engine did not accept streaming transcription.")
            async def upload():
                while (chunk := await self.queue.get()) is not None:
                    await socket.send_json({
                        "type": "input_audio_buffer.append",
                        "audio": b64encode(chunk).decode("ascii"),
                    })
                await socket.send_json({"type": "input_audio_buffer.commit", "final": True})

            upload_task = asyncio.create_task(upload())
            text = ""
            try:
                async for message in socket:
                    event = message.json()
                    kind = event["type"]
                    if kind == "conversation.item.input_audio_transcription.delta":
                        text += event["delta"]
                        await self.on_partial(text)
                    elif kind == "conversation.item.input_audio_transcription.completed":
                        return event["transcript"].strip()
                    elif kind == "error":
                        raise RuntimeError(event["error"]["message"])
                raise RuntimeError("The streaming audio connection closed.")
            finally:
                upload_task.cancel()
                await asyncio.gather(upload_task, return_exceptions=True)
