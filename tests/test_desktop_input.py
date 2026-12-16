import json
import sys
import unittest


@unittest.skipUnless(sys.platform == "win32", "Windows keyboard packet test")
class KeyboardInputTests(unittest.TestCase):
    def test_arrow_keys_have_the_extended_flag_even_when_windows_omits_it(self):
        from unittest.mock import patch
        import desktop

        with patch.object(desktop, "map_key", return_value=0x4B):
            down, up = desktop.key_events("left")
        self.assertEqual((down.data.key.scan, down.data.key.flags), (0x4B, 0x09))
        self.assertEqual((up.data.key.scan, up.data.key.flags), (0x4B, 0x0B))

    def test_generic_window_hints_accept_accessibility_titles(self):
        from app import action_args

        title = "A long window title " * 12 + "with spaces‎"
        self.assertEqual(action_args("select_window", json.dumps({"hint": title})),
                         {"hint": "A long window title " * 12 + "with spaces"})

    def test_normal_input_tools_work_without_an_application_adapter(self):
        from app import tools_for

        tools = {item["function"]["name"] for item in tools_for(True, None, "Refresh this tab.")}
        self.assertTrue({"key", "click", "inspect_desktop", "select_window"} <= tools)
        self.assertFalse({"refresh_tab", "select_browser_tab", "open_app"} & tools)

    def test_auto_language_is_sent_as_an_unspecified_language(self):
        from app import speech_language

        self.assertEqual(speech_language("auto"), "")
        self.assertEqual(speech_language(None), "")
        self.assertEqual(speech_language("DE"), "de")
