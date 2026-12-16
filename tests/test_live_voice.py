import asyncio
from time import perf_counter
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from app import Session
from realtime import PACKET_BYTES, VoiceTurn, could_be_directed
from speech_asr import transcripts_agree


class LiveIntentTests(unittest.TestCase):
    def test_speech_can_reach_classifier_in_multiple_languages(self):
        for phrase in ("Could you refresh this?", "Aktualisiere bitte die Ansicht.", "Actualiza la página.", "開いて"):
            with self.subTest(phrase=phrase):
                self.assertTrue(could_be_directed(phrase))
        self.assertFalse(could_be_directed("..."))
        self.assertFalse(could_be_directed('"Open Calculator," he said.'))
        self.assertFalse(could_be_directed("Alex, could you open Calculator?"))
        self.assertFalse(could_be_directed("Hallo Mia, mach das Fenster zu."))

    def test_ambient_transcripts_must_agree_on_words_and_order(self):
        self.assertTrue(transcripts_agree("Öffne den Rechner.", "öffne den Rechner!"))
        self.assertFalse(transcripts_agree("Don't open Calculator.", "Open Calculator."))
        self.assertFalse(transcripts_agree("", ""))


class VoiceDraftTests(unittest.IsolatedAsyncioTestCase):
    async def test_short_noise_cannot_supply_audio_for_a_draft(self):
        voice = VoiceTurn(None, manual=True)
        for spoken in [False, True, True, False, False]:
            voice.feed(bytes(PACKET_BYTES), spoken)
        self.assertEqual(voice.speech_pcm(), b"")
        for spoken in [True, False]:
            voice.feed(bytes(PACKET_BYTES), spoken)
        self.assertEqual(len(voice.speech_pcm()), 7 * PACKET_BYTES)

    async def test_only_explicit_text_submission_runs_a_command(self):
        engine = SimpleNamespace(state=lambda: {"ready": True})
        session = Session(SimpleNamespace(closed=False, send_json=AsyncMock()), engine, None)
        session.turn = AsyncMock()
        session.clearly_directed = AsyncMock(return_value=True)
        match = asyncio.get_running_loop().create_future()
        match.set_result("Open Calculator.")
        voice = SimpleNamespace(speech_pcm=lambda: b"speech", manual=False, task=match,
                                finished_at=perf_counter(), close=AsyncMock())
        with patch("app.transcribe", return_value="Open Calculator."):
            await session.finish_voice(voice)
        session.turn.assert_not_called()
        draft = session.socket.send_json.await_args_list[0].args[0]
        self.assertEqual(draft["type"], "voice_draft")
        await session.command({"type": "ask", "text": "Open Paint."})
        await session.turn_task
        session.turn.assert_awaited_once_with("Open Paint.")

    async def test_conversation_or_disagreement_does_not_create_an_ambient_draft(self):
        session = Session(SimpleNamespace(closed=False, send_json=AsyncMock()), None, None)
        for second, directed in [("Open Paint.", True), ("Alex, open Calculator.", False)]:
            match = asyncio.get_running_loop().create_future()
            match.set_result(second)
            session.clearly_directed = AsyncMock(return_value=directed)
            voice = SimpleNamespace(speech_pcm=lambda: b"speech", manual=False, task=match,
                                    finished_at=perf_counter(), close=AsyncMock())
            session.socket.send_json.reset_mock()
            with patch("app.transcribe", return_value="Alex, open Calculator."):
                await session.finish_voice(voice)
            self.assertEqual([call.args[0]["type"] for call in session.socket.send_json.await_args_list],
                             ["microphone_state"])


if __name__ == "__main__":
    unittest.main()
