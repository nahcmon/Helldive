import unittest

from realtime import could_be_directed, voice_action, voice_correction


class LiveIntentTests(unittest.TestCase):
    def test_natural_commands_can_reach_the_address_classifier(self):
        self.assertTrue(could_be_directed("Open Calculator, please."))
        self.assertTrue(could_be_directed("Could you refresh this tab?"))
        self.assertTrue(could_be_directed("Hey, could you refresh this tab?"))
        self.assertTrue(could_be_directed("Wait.", active=True))
        self.assertFalse(could_be_directed("Wait."))
        self.assertFalse(could_be_directed("She told me to open Calculator."))
        self.assertFalse(could_be_directed('"Open Calculator," he said.'))

    def test_explicit_launch_has_a_complete_app_name(self):
        phrase = "Could you open Calculator, and tell me when it's ready?"
        name, app, consumed = voice_action(phrase)
        self.assertEqual((name, app), ("open_app", "calculator"))
        self.assertEqual(phrase[consumed:], ", and tell me when it's ready?")
        self.assertEqual(voice_action("Öffne den Rechner und warte.")[:2], ("open_app", "calculator"))

    def test_partial_or_different_app_does_not_launch(self):
        for phrase in ("Open calc", "Open calculator settings", "Open Paint.NET", "Don't open Notepad"):
            with self.subTest(phrase=phrase):
                self.assertIsNone(voice_action(phrase))

    def test_scroll_can_start_before_the_followup(self):
        self.assertEqual(voice_action("Scroll down and describe the graph")[:2], ("scroll", "down"))

    def test_correction_discards_the_first_instruction(self):
        self.assertEqual(voice_correction("Open Calculator. Wait, cancel that."), ("cancel that", ""))
        self.assertEqual(voice_correction("Open Calculator, actually open Paint."), ("actually", "open Paint."))
        self.assertEqual(voice_correction("Cancel Save."), ("cancel", ""))
        self.assertEqual(voice_correction("Stop listening."), ("stop listening", ""))
        self.assertIsNone(voice_correction("Wait for it to load"))
        self.assertIsNone(voice_correction("Stop sharing"))


if __name__ == "__main__":
    unittest.main()
