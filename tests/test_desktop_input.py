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

    def test_tab_hints_accept_accessibility_titles(self):
        from app import action_args

        title = "A long tab title " * 12 + "with\u202fspaces\u200e"
        self.assertEqual(action_args("select_browser_tab", json.dumps({"hint": title})),
                         {"hint": "A long tab title " * 12 + "with spaces"})

    def test_refresh_without_a_title_uses_current_tab(self):
        from app import action_args

        for raw in ('{}', '{"hint":null}', '{"hint":"  "}'):
            with self.subTest(raw=raw):
                self.assertEqual(action_args("refresh_tab", raw), {"hint": ""})
        with self.assertRaises(ValueError):
            action_args("select_browser_tab", '{"hint":null}')
