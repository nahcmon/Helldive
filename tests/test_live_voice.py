import unittest

from realtime import could_be_directed, voice_correction


class LiveIntentTests(unittest.TestCase):
    def test_speech_can_reach_classifier_in_multiple_languages(self):
        for phrase in ("Could you refresh this?", "Aktualisiere bitte die Ansicht.", "Actualiza la página.", "開いて"):
            with self.subTest(phrase=phrase):
                self.assertTrue(could_be_directed(phrase))
        self.assertFalse(could_be_directed("..."))
        self.assertFalse(could_be_directed('"Open Calculator," he said.'))

    def test_correction_discards_the_first_instruction(self):
        self.assertEqual(voice_correction("Open Calculator. Wait, cancel that."), ("cancel that", ""))
        self.assertEqual(voice_correction("Open Calculator, actually open Paint."), ("actually", "open Paint."))
        self.assertEqual(voice_correction("Cancel Save."), ("cancel", ""))
        self.assertEqual(voice_correction("Stop listening."), ("stop listening", ""))
        self.assertIsNone(voice_correction("Wait for it to load"))
        self.assertIsNone(voice_correction("Stop sharing"))


if __name__ == "__main__":
    unittest.main()
