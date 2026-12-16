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
