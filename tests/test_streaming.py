"""Loopback tests. No TV, display capture, or browser required."""
import http.server
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request

from mirror import publish
from webrtc_cast import handler

client = build_opener(ProxyHandler({}))


class StreamingTests(unittest.TestCase):
    def test_short_segments(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with publish(folder, '127.0.0.1', '127.0.0.1') as (_, url):
                for n in (0, 1, 2):
                    (folder / 'track0.m3u8').write_text(f'#EXTM3U\n#EXT-X-TARGETDURATION:{n}\n')
                    with client.open(url.replace('live.m3u8', 'track0.m3u8')) as r:
                        self.assertEqual(r.read(), f'#EXTM3U\n#EXT-X-TARGETDURATION:{max(n,1)}\n'.encode())

    def page(self, role, allowed='127.0.0.1'):
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0),
                    handler(role, allowed, '/test/', self.messages))
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, args=(.05,), daemon=True).start()
        return f'http://127.0.0.1:{server.server_port}'

    def setUp(self):
        self.messages = {}

    def test_signaling(self):
        mac, tv = self.page('sender'), self.page('receiver')
        for src, dst, kind in [(mac, tv, 'offer'), (tv, mac, 'answer')]:
            data = ('{"type":"%s","sdp":"test"}' % kind).encode()
            headers = {'Origin': src, 'Content-Type': 'application/json'}
            with client.open(Request(src+'/test/signal', data, headers)) as r:
                self.assertEqual(r.status, 200)
            with client.open(dst+'/test/signal') as r:
                self.assertEqual(r.read(), data)

    def test_wrong_address_and_origin(self):
        with self.assertRaises(HTTPError) as err:
            client.open(self.page('receiver', '192.0.2.1')+'/test/')
        self.assertEqual(err.exception.code, 404)
        err.exception.close()
        with self.assertRaises(HTTPError) as err:
            client.open(Request(self.page('sender')+'/test/signal', b'{}',
                                {'Origin':'http://example.org','Content-Type':'application/json'}))
        self.assertEqual(err.exception.code, 403)
        err.exception.close()
        self.assertFalse(self.messages)
