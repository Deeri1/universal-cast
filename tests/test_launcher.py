import subprocess
import unittest
from unittest.mock import patch

import launcher


class LauncherTests(unittest.TestCase):
    def test_all_modes(self):
        for label, (script, *options) in launcher.MODES.items():
            with self.subTest(label=label):
                replies = []
                if script == "universal_cast.py":
                    if options != ["Cast.mp4"]:
                        path = "/tmp/Summer's movie (2026).mp4"
                        replies.append(path)
                        options.append(path)
                    replies.append("DLNA")
                    options.extend(["--mode", "dlna"])
                with patch("launcher.dialog", side_effect=replies):
                    args = launcher.command(label)
                self.assertEqual(args[2:], [str(launcher.ROOT / script), *options])
                subprocess.run([*args, "--help"], check=True, stdout=subprocess.DEVNULL)

    def test_protocols_and_back(self):
        sound = next(k for k in launcher.MODES if k.startswith("Sound test"))
        for label, flag in launcher.PROTOCOLS.items():
            with patch("launcher.dialog", return_value=label):
                self.assertEqual(launcher.command(sound)[-2:], ["--mode", flag])
        file = next(k for k in launcher.MODES if k.startswith("Cast a file"))
        with patch("launcher.dialog", return_value=""):
            self.assertIsNone(launcher.command(file))
            self.assertIsNone(launcher.command(sound))

    def test_return_after_interrupt(self):
        with patch("launcher.dialog", side_effect=[next(iter(launcher.MODES)), ""]) as menu, \
                patch("launcher.subprocess.Popen") as popen:
            wait = popen.return_value.__enter__.return_value.wait
            wait.side_effect = [KeyboardInterrupt, 0]
            launcher.main()
            self.assertEqual(wait.call_count, 2)
            self.assertEqual(menu.call_count, 2)
