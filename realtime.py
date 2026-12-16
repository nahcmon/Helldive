"""Schedule a streamed utterance independently of the visual model lane."""

import asyncio
from base64 import b64encode
import re
from time import perf_counter

from microphone import SpeechDetector

PACKET_BYTES = 2560  # 80 ms of PCM16 at 16 kHz
DIRECT_ADDRESS = re.compile(r"^(?:(?:hey|hi|hallo|hola|salut|ciao|oi)\s+)?[^\W\d_][\w'’-]*\s*[,，]", re.I)


def could_be_directed(text):
    cleaned = text.strip(" .!?—")
    return bool(cleaned and not cleaned.startswith(('"', '“', "'"))
                and not DIRECT_ADDRESS.match(cleaned)
                and any(character.isalpha() for character in cleaned))


class VoiceTurn:
    def __init__(self, engine, manual=False):
        self.engine = engine
        self.manual = manual
        self.queue = asyncio.Queue(maxsize=64)
        self.pcm = bytearray()
        self.finished_at = None
        self.first_voiced = None
        self.last_voiced = 0
        self.voiced_packets = 0
        self.detector = None
        self.task = None if manual else asyncio.create_task(self._run())

    def feed(self, chunk, spoken=None):
        if self.finished_at is not None or len(chunk) != PACKET_BYTES or len(self.pcm) >= 576_000:
            return
        if spoken is None:
            if self.detector is None:
                self.detector = SpeechDetector()
            _, spoken = self.detector.sample(chunk)
        if spoken:
            if self.first_voiced is None:
                self.first_voiced = len(self.pcm)
            self.last_voiced = len(self.pcm) + PACKET_BYTES
            self.voiced_packets += 1
        self.pcm.extend(chunk)
        if self.task and not self.task.done():
            try:
                self.queue.put_nowait(chunk)
            except asyncio.QueueFull:
                self.task.cancel()

    def speech_pcm(self):
        if self.voiced_packets < 3 or self.first_voiced is None:
            return b""
        return bytes(self.pcm[max(0, self.first_voiced - 3 * PACKET_BYTES):self.last_voiced + 3 * PACKET_BYTES])

    def end(self):
        self.finished_at = perf_counter()
        if self.task and not self.task.done():
            try:
                self.queue.put_nowait(None)
            except asyncio.QueueFull:
                self.task.cancel()

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def _run(self):
        async with await self.engine.realtime() as socket:
            hello = await socket.receive_json(timeout=8)
            if hello["type"] != "session.created":
                raise RuntimeError("The engine did not open a streaming audio session.")
            await socket.send_json({"type": "session.update", "session": {
                "type": "transcription", "max_output_tokens": 112,
            }})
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
            try:
                async for message in socket:
                    event = message.json()
                    kind = event["type"]
                    if kind == "conversation.item.input_audio_transcription.completed":
                        return event["transcript"].strip()
                    elif kind == "error":
                        raise RuntimeError(event["error"]["message"])
                raise RuntimeError("The streaming audio connection closed.")
            finally:
                upload_task.cancel()
                await asyncio.gather(upload_task, return_exceptions=True)
