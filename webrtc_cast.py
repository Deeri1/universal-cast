"""One local WebRTC session. The TV needs a browser, not an installed app."""
import argparse
import http.server
import ipaddress
import json
import secrets
import socket
import subprocess
import threading
from pathlib import Path

from universal_cast import discover


def handler(role, allowed_ip, path, messages):
    sender = role == 'sender'
    page = Path(__file__).with_name('peer.html').read_bytes().replace(
        b'__ROLE__', role.encode())

    class Peer(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def allowed(self):
            host, port = self.server.server_address
            return (self.client_address[0] == allowed_ip and
                    self.headers.get('Host') == f'{host}:{port}' and self.path.startswith(path))

        def respond(self, data, mime='application/json'):
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if not self.allowed():
                return self.send_error(404)
            if self.path == path:
                print(role, 'page opened', flush=True)
                return self.respond(page, 'text/html; charset=utf-8')
            if self.path == path + 'signal':
                return self.respond(messages.get('answer' if sender else 'offer', b'null'))
            self.send_error(404)

        def do_POST(self):
            if (not self.allowed() or self.path != path + 'signal' or
                    self.headers.get('Content-Type') != 'application/json' or
                    self.headers.get('Origin') != 'http://' + self.headers['Host']):
                return self.send_error(403)
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 131072:
                    raise ValueError
                data = self.rfile.read(size)
                msg = json.loads(data)
                kind = 'offer' if sender else 'answer'
                if not isinstance(msg, dict):
                    raise ValueError
                if msg.get('event') in ('unsupported', 'connected', 'failed', 'playing', 'blocked'):
                    print(role, msg['event'], flush=True)
                elif msg.get('type') == kind and isinstance(msg.get('sdp'), str):
                    messages.setdefault(kind, data)
                    print(role, kind, flush=True)
                else:
                    raise ValueError
            except (ValueError, RecursionError):
                return self.send_error(400)
            self.respond(b'true')

    return Peer


def serve(tv, ip, port, launch=True):
    messages = {}
    key = '/' + secrets.token_urlsafe(18) + '/'
    with http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler(
            'sender', '127.0.0.1', key, messages)) as mac, \
            http.server.ThreadingHTTPServer((ip, port), handler(
                'receiver', tv, '/', messages)) as receiver:
        url = f'http://127.0.0.1:{mac.server_port}{key}'
        print(f'TV browser: http://{ip}:{receiver.server_port}/', flush=True)
        print(f'Mac browser: {url}', flush=True)
        print('Keep this window open. Control-C stops the session.', flush=True)
        threading.Thread(target=mac.serve_forever, daemon=True).start()
        try:
            if launch:
                subprocess.run(['open', '-a', 'Google Chrome', url], check=False)
            receiver.serve_forever()
        finally:
            mac.shutdown()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', type=ipaddress.IPv4Address)
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--no-open', action='store_true')
    args = parser.parse_args()
    try:
        if not args.host:
            devices = list(discover())
            for i, address in enumerate(devices, 1):
                print(i, address)
            choice = input('TV number or IPv4 address (blank cancels) ').strip()
            if not choice:
                raise SystemExit
            if choice.isdigit() and 1 <= int(choice) <= len(devices):
                choice = devices[int(choice)-1]
            args.host = ipaddress.IPv4Address(choice)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect((str(args.host), 1900))
            serve(str(args.host), sock.getsockname()[0], args.port, not args.no_open)
    except KeyboardInterrupt:
        print('Stopped.')
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc))
