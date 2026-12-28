#!/usr/bin/env python3
"""Small local Cast sender, using only the Python standard library."""
import argparse
import http.server
import ipaddress
import json
import mimetypes
import re
import socket
import ssl
import struct
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape


def varint(n):
    result = bytearray()
    while n >= 128:
        result.append((n & 127) | 128)
        n >>= 7
    return bytes(result) + bytes([n])


def encode(source, destination, namespace, payload):
    fields = {2: source, 3: destination, 4: 'urn:x-cast:com.google.cast.' + namespace,
              6: json.dumps(payload)}
    data = b'\x08\x00\x28\x00'
    for k, v in fields.items():
        b = v.encode()
        data += bytes([k * 8 + 2]) + varint(len(b)) + b
    return struct.pack('>I', len(data)) + data


def decode(data):
    pos = 0

    def number():
        nonlocal pos
        value = 0
        for shift in range(0, 70, 7):
            b = data[pos]
            pos += 1
            value |= (b & 127) << shift
            if b < 128:
                return value
        raise ValueError('Bad Cast varint')

    while pos < len(data):
        tag = number()
        if tag & 7 == 0:
            number()
        elif tag & 7 == 2:
            size = number()
            if tag == 50:
                return json.loads(data[pos:pos + size])
            pos += size
        else:
            raise ValueError('Unexpected Cast field')
    return {}


class Cast:
    def __init__(self, host, port=8009):
        # Cast devices use self-signed certificates. Use on trusted LANs only.
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        self.sock = ctx.wrap_socket(socket.create_connection((host, port), 5))
        self.ip = self.sock.getsockname()[0]
        self.src = 'sender-' + uuid.uuid4().hex[:8]
        self.seq = 0
        self.buffer = bytearray()
        self.ping = time.monotonic()
        self.connect('receiver-0')

    def send(self, namespace, kind, dst='receiver-0', **args):
        self.sock.sendall(encode(self.src, dst, namespace, dict(type=kind, **args)))

    def connect(self, dst):
        self.send('tp.connection', 'CONNECT', dst, origin={})

    def receive(self, deadline):
        while time.monotonic() < deadline:
            if time.monotonic() - self.ping > 5:
                self.send('tp.heartbeat', 'PING')
                self.ping = time.monotonic()
            if len(self.buffer) >= 4:
                size = struct.unpack('>I', self.buffer[:4])[0]
                if size > 2097152:
                    raise ValueError('Oversized Cast frame')
                if len(self.buffer) >= size + 4:
                    msg = decode(self.buffer[4:4+size])
                    del self.buffer[:4+size]
                    if msg.get('type') == 'PING':
                        self.send('tp.heartbeat', 'PONG')
                        continue
                    return msg
            self.sock.settimeout(1)
            try:
                chunk = self.sock.recv(16384)
            except TimeoutError:
                continue
            if not chunk:
                raise ConnectionError('TV closed connection')
            self.buffer.extend(chunk)
        raise TimeoutError('No response from TV')

    def request(self, kind, dst='receiver-0', timeout=12, **args):
        self.seq += 1
        self.send('receiver' if dst == 'receiver-0' else 'media', kind, dst,
                  requestId=self.seq, **args)
        deadline = time.monotonic() + timeout
        while True:
            msg = self.receive(deadline)
            if msg.get('requestId') == self.seq:
                return msg


def serve(ip, host, path):
    key = '/' + uuid.uuid4().hex + path.suffix.lower()
    mime = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
    size = path.stat().st_size

    class Media(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_HEAD(self):
            if self.path != key or self.client_address[0] != host:
                return self.send_error(404)
            start, end = 0, size - 1
            header = self.headers.get('Range')
            if header:
                m = re.fullmatch(r'bytes=(\d*)-(\d*)', header)
                if not m or not any(m.groups()):
                    return self.send_error(416)
                a, b = m.groups()
                if a:
                    start = int(a)
                    if b:
                        end = min(end, int(b))
                else:
                    start = max(0, size - int(b))
                if start > end:
                    return self.send_error(416)
            self.send_response(206 if header else 200)
            if header:
                self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(end-start+1))
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.send_header('transferMode.dlna.org', 'Streaming')
            self.end_headers()
            if self.command == 'GET':
                with path.open('rb') as f:
                    f.seek(start)
                    remaining = end-start+1
                    try:
                        while remaining:
                            chunk = f.read(min(remaining, 65536))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            remaining -= len(chunk)
                            self.server.fetched.set()
                    except ConnectionError:
                        pass

        do_GET = do_HEAD

    server = http.server.ThreadingHTTPServer((ip, 0), Media)
    server.fetched = threading.Event()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f'http://{ip}:{server.server_port}{key}', mime


def discover():
    devices = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        packet = ('M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n'
                  'MAN: "ssdp:discover"\r\nMX: 1\r\nST: ssdp:all\r\n\r\n')
        for _ in range(2):
            sock.sendto(packet.encode(), ('239.255.255.250', 1900))
        end = time.monotonic() + 2.2
        while time.monotonic() < end:
            sock.settimeout(max(.01, end-time.monotonic()))
            try:
                data, (host, _) = sock.recvfrom(8192)
            except TimeoutError:
                break
            headers = {}
            for line in data.decode('latin1').splitlines():
                name, _, value = line.partition(':')
                headers[name.lower()] = value.strip()
            st = headers.get('st', '').lower()
            if 'mediarenderer:' in st or 'avtransport:' in st:
                devices.setdefault(host, {})['dlna'] = headers.get('location')
            if 'dial-multiscreen-org' in st:
                devices.setdefault(host, {})['dial'] = True
    return devices


class Direct(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


http_client = urllib.request.build_opener(urllib.request.ProxyHandler({}), Direct())


def xml(req):
    with http_client.open(req, timeout=5) as response:
        return ET.fromstring(response.read(512000))


def local_url(host, location):
    parts = urllib.parse.urlsplit(location)
    if parts.scheme != 'http' or not parts.hostname:
        raise ValueError('Invalid DLNA URL')
    return parts._replace(netloc=f'{host}:{parts.port or 80}').geturl()


class Renderer:
    def __init__(self, host, location):
        desc = local_url(host, location)
        for service in xml(desc).iterfind('.//{*}service'):
            kind = service.findtext('{*}serviceType', '')
            if re.fullmatch(r'urn:schemas-upnp-org:service:AVTransport:\d+', kind):
                self.kind = kind
                self.endpoint = local_url(host, urllib.parse.urljoin(
                    desc, service.findtext('{*}controlURL')))
                return
        raise ValueError('No AVTransport service')

    def action(self, name, **args):
        params = ''.join(f'<{k}>{escape(v)}</{k}>' for k, v in args.items())
        body = ('<?xml version="1.0"?>'
                '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
                's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
                f'<s:Body><u:{name} xmlns:u="{self.kind}"><InstanceID>0</InstanceID>'
                f'{params}</u:{name}></s:Body></s:Envelope>')
        return xml(urllib.request.Request(self.endpoint, body.encode(), {
            'Content-Type': 'text/xml; charset="utf-8"',
            'SOAPAction': f'"{self.kind}#{name}"'}))

    def state(self):
        return self.action('GetTransportInfo').findtext('.//{*}CurrentTransportState')

    def play(self, url, mime):
        category = {'video': 'videoItem', 'audio': 'audioItem', 'image': 'imageItem'}[mime.split('/')[0]]
        metadata = ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
                    'xmlns:dc="http://purl.org/dc/elements/1.1/" '
                    'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
                    '<item id="1" parentID="0" restricted="1"><dc:title>Universal Cast</dc:title>'
                    f'<upnp:class>object.item.{category}</upnp:class>'
                    f'<res protocolInfo="http-get:*:{mime}:*">{escape(url)}</res></item></DIDL-Lite>')
        self.action('SetAVTransportURI', CurrentURI=url, CurrentURIMetaData=metadata)
        self.action('Play', Speed='1')


def play_cast(host, url, mime, server):
    c = Cast(host)
    session = None
    try:
        info = c.request('GET_STATUS')['status']
        print('TV volume', info.get('volume', {}).get('level'), 'muted', info.get('volume', {}).get('muted'))
        app = next(iter(info.get('applications', [])), {})
        if app.get('appId') != 'CC1AD845':
            result = c.request('LAUNCH', appId='CC1AD845', timeout=35)
            app = next(iter(result.get('status', {}).get('applications', [])), {})
        if app.get('appId') != 'CC1AD845':
            raise ValueError('Media receiver unavailable')
        dst = app['transportId']
        session = app['sessionId']
        c.connect(dst)
        msg = c.request('LOAD', dst, timeout=25, media=dict(
            contentId=url, contentType=mime, streamType='BUFFERED'), autoplay=True, currentTime=0)
        deadline = time.monotonic() + 25
        started = False
        while True:
            status = next(iter(msg.get('status', [])), {})
            state = status.get('playerState')
            if status.get('media', {}).get('contentId', url) != url:
                session = None
                return
            if started and (not state or state == 'IDLE'):
                return
            if state in ('PLAYING', 'PAUSED') and server.fetched.is_set():
                if not started:
                    print('TV fetched file. Tracks', [t['type'] for t in status.get('media', {}).get('tracks', [])],
                          'Stream volume', status.get('volume'))
                started = True
            if not started and (time.monotonic() > deadline or msg.get('type') != 'MEDIA_STATUS'
                                or status.get('idleReason') == 'ERROR'):
                raise ValueError('Cast playback failed')
            print('Cast', state, round(status.get('currentTime', 0), 1), flush=True)
            time.sleep(2)
            msg = c.request('GET_STATUS', dst)
    finally:
        if session:
            try:
                c.send('receiver', 'STOP', sessionId=session, requestId=c.seq+1)
            except OSError:
                pass
        c.sock.close()


def play_dlna(host, location, url, mime, server):
    r = Renderer(host, location)
    r.play(url, mime)
    deadline = time.monotonic()+25
    started = False
    try:
        while True:
            time.sleep(2)
            state = r.state()
            position = r.action('GetPositionInfo')
            uri = position.findtext('.//{*}TrackURI')
            if uri and uri.startswith('http') and uri != url:
                return
            print('DLNA', state, position.findtext('.//{*}RelTime'), flush=True)
            if state == 'PLAYING' and server.fetched.is_set():
                started = True
            if started and state in ('NO_MEDIA_PRESENT', 'STOPPED'):
                return
            if not started and time.monotonic() > deadline:
                raise ValueError('DLNA playback failed')
    except KeyboardInterrupt:
        r.action('Stop')
        raise


def play(host, location, path, mode):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect((host, 8009))
        ip = sock.getsockname()[0]
    server, url, mime = serve(ip, host, path)
    try:
        if mode != 'dlna':
            try:
                return play_cast(host, url, mime, server)
            except (OSError, ValueError, KeyError) as err:
                if mode == 'cast' or not location or server.fetched.is_set():
                    raise
                print('Cast unavailable, trying DLNA.', err)
        if not location:
            raise ValueError('No DLNA renderer discovered')
        play_dlna(host, location, url, mime, server)
    finally:
        server.shutdown()
        server.server_close()


def stereo(source, output):
    print('Preparing stereo AAC. The original file stays unchanged.')
    subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-i', str(source),
                    '-map', '0:V:0?', '-map', '0:a:0', '-c:v', 'copy',
                    '-c:a', 'aac', '-ac', '2', '-ar', '48000', '-b:a', '160k',
                    '-movflags', '+faststart', str(output)], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file', type=Path, nargs='?', default=Path(__file__).with_name('Cast.mp4'))
    parser.add_argument('--host', type=ipaddress.IPv4Address)
    parser.add_argument('--mode', choices=['auto', 'cast', 'dlna'], default='auto')
    parser.add_argument('--stereo', action='store_true', help='prepare a stereo AAC copy using FFmpeg')
    args = parser.parse_args()
    path = args.file.resolve(strict=True)
    if not path.is_file() or not (mimetypes.guess_type(path.name)[0] or '').startswith(('video/', 'audio/')):
        parser.error('Choose a video or audio file')
    print('Looking for TVs on this network…')
    devices = {} if args.host and args.mode == 'cast' else discover()
    if args.host:
        host = str(args.host)
    else:
        for i, (addr, features) in enumerate(devices.items(), 1):
            print(i, addr, ', '.join(features))
        if devices:
            choice = input('TV number or IP address [1] ').strip() or '1'
            if choice.isdigit() and 1 <= int(choice) <= len(devices):
                choice = list(devices)[int(choice)-1]
        else:
            choice = input('Discovery found no TV. Enter the Cast IPv4 address ')
        host = str(ipaddress.IPv4Address(choice))
    location = devices.get(host, {}).get('dlna')
    print(f'Sending to {host}. Keep this window open. Press Control-C to stop.')
    if args.stereo:
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / 'media.mp4'
            stereo(path, output)
            play(host, location, output, args.mode)
    else:
        play(host, location, path, args.mode)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('Stopped.')
    except (OSError, ValueError, KeyError, ET.ParseError, subprocess.CalledProcessError) as err:
        raise SystemExit(f'Playback failed. {err}')
