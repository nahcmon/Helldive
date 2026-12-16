"""Schedule a streamed utterance independently of the visual model lane."""

import asyncio
from base64 import b64encode
from io import BytesIO
import re
from time import perf_counter
import wave

from aiohttp import ClientError

PACKET_BYTES = 2560  # 80 ms of PCM16 at 16 kHz
OPEN = re.compile(
    r"^\s*(?:(?:can|could|would) you\s+)?(?:please\s+)?"
    r"(?:open(?: up)?|launch|start)\s+(?:the\s+)?"
    r"(?P<app>notepad|calculator|paint)\b(?=\s*(?:\.(?=\s|$)|[,!?;—-]|$|(?:and|then|so|to|for me)\b))", re.I
)
SCROLL = re.compile(
    r"^\s*(?:please\s+)?scroll\s+(?P<direction>up|down)\b"
    r"(?=\s*(?:[.,!?;—-]|$|(?:and|then|so|to|a little)\b))", re.I
)
MARK = re.compile(r"^\s*(?:please\s+)?(?:point (?:at|to)|highlight|show me where(?: to click)?)\s+\w", re.I)
CLICK = re.compile(r"^\s*(?:please\s+)?(?:click|tap|press)\s+(?:on\s+)?\w", re.I)
REQUEST = re.compile(
    r"^(?:please\b|(?:can|could|would|will) you\b|(?:i want|i need|i'd like) you to\b|"
    r"what\b|where\b|how\b|who\b|which\b|"
    r"open\b|launch\b|start\b|stop\b|wait\b|cancel\b|go\b|visit\b|refresh\b|reload\b|"
    r"search\b|find\b|browse\b|play\b|show\b|share\b|tell\b|describe\b|highlight\b|point\b|"
    r"scroll\b|click\b|tap\b|press\b|type\b|write\b|move\b|drag\b|switch\b|select\b|"
    r"use\b|apply\b|dismiss\b|read\b|answer\b|check\b|close\b|save\b|copy\b|paste\b|"
    r"compare\b|summari[sz]e\b|take\b|make\b|turn\b|mute\b|unmute\b|look\b|continue\b|"
    r"annotate\b|draw\b|sketch\b|put\b|edit\b|erase\b|remove\b|delete\b|resize\b|recolor\b|clear\b|"
    r"bitte\b|kannst du\b|öffne\b|starte\b|stopp\b|warte\b|suche\b|zeig\b|spiele\b|"
    r"aktualisiere\b|scroll(?:e)?\b|klick\b|drück\b|schreib\b|lies\b)", re.I
)
GERMAN_OPEN = re.compile(
    r"^\s*(?:bitte\s+)?(?:öffne|starte)\s+(?:(?:den|das|die)\s+)?"
    r"(?P<app>texteditor|editor|notepad|taschenrechner|rechner|paint)\b"
    r"(?=\s*(?:\.(?=\s|$)|[,!?;—-]|$|(?:und|dann|damit)\b))", re.I
)
GERMAN_SCROLL = re.compile(r"^\s*(?:bitte\s+)?scroll(?:e)?\s+nach\s+(?P<direction>oben|unten)\b", re.I)
CORRECTION = re.compile(
    r"(?:^|[.,;!?…—]|\b(?:and then|then|but)\b)\s*(?:no[,.]?\s+)?"
    r"(?P<cue>stop listening|nicht mehr zuhören|cancel(?: that)?|never mind|hold on|actually|wait\b(?!\s+for)|"
    r"stop (?:now|that)|stop(?=\s*[.!?,;]|$)|no\s*,|stopp|warte\b(?!\s+auf)|abbrechen|doch nicht|nein\s*,)"
    r"(?=\W|$)", re.I
)


def voice_action(text):
    if match := OPEN.match(text):
        return "open_app", match["app"].lower(), match.end()
    if match := SCROLL.match(text):
        return "scroll", match["direction"].lower(), match.end()
    if match := GERMAN_OPEN.match(text):
        app = match["app"].lower()
        if app in {"taschenrechner", "rechner"}:
            app = "calculator"
        elif app in {"editor", "texteditor"}:
            app = "notepad"
        return "open_app", app, match.end()
    if match := GERMAN_SCROLL.match(text):
        return "scroll", "up" if match["direction"].lower() == "oben" else "down", match.end()
    return None


def voice_correction(text):
    matches = list(CORRECTION.finditer(text))
    if matches:
        match = matches[-1]
        cue = match["cue"].lower().strip(" ,")
        rest = text[match.end():]
        if cue.startswith(("cancel", "stop", "abbrechen")) and not re.match(r"\s*[,.;—]|\s*(?:and then|then|dann)\b", rest, re.I):
            rest = ""
        rest = rest.lstrip(" ,.!—-")
        rest = re.sub(r"^instead[,: ]+", "", rest, flags=re.I)
        return cue, rest
    return None


def wav_bytes(pcm):
    sample = BytesIO()
    with wave.open(sample, "wb") as file:
        file.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        file.writeframes(pcm)
    return sample.getvalue()


def could_be_directed(text, active=False):
    cleaned = text.strip(" .!?—")
    if not cleaned or cleaned.startswith(('"', '“', "'")):
        return False
    if active and voice_correction(cleaned):
        return True
    if len(cleaned.split()) < 2:
        return False
    direct = re.sub(r"^(?:(?:um|uh|okay|ok|hey|so|alright)[,\s]+)+", "", cleaned, flags=re.I)
    return bool(REQUEST.match(direct) or
                re.match(r"^(?:hey|ok(?:ay)?|hi)[,\s]+\w+[,!:]", cleaned, re.I) or
                re.match(r"^[^,\s]+,\s+\w", cleaned))


class VoiceTurn:
    def __init__(self, engine, on_partial, on_preview, language="en"):
        self.engine = engine
        self.language = language
        self.on_partial = on_partial
        self.queue = asyncio.Queue(maxsize=64)
        self.pcm = bytearray()
        self.finished_at = None
        self.started_at = perf_counter()
        self.changed = asyncio.Event()
        self.preview = ""
        self.preview_tail = False
        self.clause_pause = False
        self.quiet_packets = 0
        self.last_loud = 0
        self.voiced_packets = 0
        self.early = ()
        self.early_text = ""
        self.corrected = False
        self.addressed = False
        self.address_check = ""
        self.address_result = False
        self.manual = False
        self.preview_task = asyncio.create_task(self._preview(on_preview))
        self.task = asyncio.create_task(self._run())

    def feed(self, chunk):
        if self.finished_at is not None or len(chunk) != PACKET_BYTES or len(self.pcm) >= 576_000:
            return
        self.pcm.extend(chunk)
        samples = memoryview(chunk).cast("h")
        if sum(sample * sample for sample in samples) > len(samples) * 280 ** 2:
            self.quiet_packets = 0
            self.last_loud = len(self.pcm) // PACKET_BYTES
            self.voiced_packets += 1
        else:
            self.quiet_packets += 1
        self.changed.set()
        if not self.task.done():
            try:
                self.queue.put_nowait(chunk)
            except asyncio.QueueFull:
                self.task.cancel()

    def end(self):
        self.finished_at = perf_counter()
        self.changed.set()
        if not self.task.done():
            try:
                self.queue.put_nowait(None)
            except asyncio.QueueFull:
                self.task.cancel()

    def fallback_wav(self):
        return b64encode(wav_bytes(self.pcm)).decode("ascii")

    async def close(self):
        self.task.cancel()
        await self.stop_preview()
        await asyncio.gather(self.task, return_exceptions=True)

    async def stop_preview(self):
        self.preview_task.cancel()
        await asyncio.gather(self.preview_task, return_exceptions=True)

    async def _preview(self, on_preview):
        last_packet = 0
        last_loud = 0
        while self.finished_at is None:
            await self.changed.wait()
            self.changed.clear()
            count = len(self.pcm) // PACKET_BYTES
            pause = self.quiet_packets >= 2 and count - last_packet >= 4
            interval = 4 if self.early else 6
            if self.voiced_packets < 4 or count < 8 or self.last_loud == last_loud:
                continue
            if not pause and count - last_packet < interval:
                continue
            last_packet, last_loud = count, self.last_loud
            self.clause_pause = pause
            # Keep the whole opening clause and a bounded rolling view of later speech.
            self.preview_tail = count > 62
            window = self.pcm[-52 * PACKET_BYTES:] if self.preview_tail else self.pcm
            try:
                text = await self.engine.preview_transcript(wav_bytes(window), self.language)
            except (ClientError, TimeoutError, RuntimeError, ValueError, KeyError):
                continue
            if self.finished_at is None and text and text != self.preview:
                self.preview = text
                await on_preview(self, text)

    async def _run(self):
        async with await self.engine.realtime() as socket:
            hello = await socket.receive_json(timeout=8)
            if hello["type"] != "session.created":
                raise RuntimeError("The engine did not open a streaming audio session.")
            session = {"type": "transcription", "max_output_tokens": 112}
            if self.language:
                session["audio"] = {"input": {"transcription": {"language": self.language}}}
            await socket.send_json({"type": "session.update", "session": session})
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
