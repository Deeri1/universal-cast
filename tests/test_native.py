"""Exercise the native sender control pipe without launching Chrome or a TV."""
import os
import time
import unittest
from unittest.mock import patch

from native_cast import Chrome, active, run


class NativeTests(unittest.TestCase):
    def test_pipe_routes_and_disconnect(self):
        c = Chrome.__new__(Chrome)
        c.buf = bytearray()
        c.rx, tx = os.pipe()
        self.addCleanup(os.close, c.rx)
        self.addCleanup(os.close, tx)
        os.write(tx, b'{"method":"Cast.sinksUpdated","params":{"sinks":[{"name":"TV","session":"Casting tab"}]}}\0'
                     b'{"method":"Cast.sinksUpdated","params":{"sinks":[]}}\0')
        c.recv(time.monotonic() + 1)
        self.assertTrue(active(c, 'TV'))
        self.assertFalse(active(c, 'Other'))
        c.recv(time.monotonic() + 1)
        self.assertFalse(active(c, 'TV'))

    @patch('native_cast.chrome')
    def test_never_take_over_busy_or_ambiguous_receiver(self, chrome):
        c = chrome.return_value.__enter__.return_value
        for sinks in [[{'name': 'TV', 'session': 'Movie'}],
                      [{'name': 'TV'}, {'name': 'TV'}], [{'name': 'Other'}]]:
            c.sinks = sinks
            with self.assertRaises(RuntimeError):
                run('TV', 1, False)
            c.call.assert_not_called()

    @patch('native_cast.chrome')
    def test_failed_connection_does_not_capture(self, chrome):
        c = chrome.return_value.__enter__.return_value
        c.sinks = [{'name': 'TV'}]
        with patch('native_cast.desktop') as desktop:
            with self.assertRaisesRegex(RuntimeError, 'confirm'):
                run('TV', 1, False)
            desktop.assert_not_called()
        c.call.assert_called_with('Cast.stopCasting', sinkName='TV')
