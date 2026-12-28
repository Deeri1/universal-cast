"""Live main-display and system audio sender for macOS."""
import argparse
import contextlib
import http.server
import ipaddress
import re
import signal
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path

from universal_cast import Cast, discover

ROOT = Path(__file__).resolve().parent


@contextlib.contextmanager
def pipeline(folder, stable=False, movie=False, original=False, balanced=False, fps36=False):
    source = ROOT / 'Capture.swift'
    binary = ROOT / '.capture'
    if not binary.exists() or binary.stat().st_mtime < source.stat().st_mtime:
        subprocess.run(['swiftc', '-suppress-warnings', '-O', '-parse-as-library',
                        str(source), '-o', str(binary)], check=True)
    flags = [name for name, enabled in (
        ('--original', original), ('--balanced', balanced), ('--fps36', fps36),
        ('--movie', movie), ('--stable', stable),
    ) if enabled]
    long_segments = bool(flags)
    capture = subprocess.Popen([binary, *flags], stdout=subprocess.PIPE)
    mux = None
    try:
        probe = [] if long_segments else ['-analyzeduration', '200000', '-probesize', '65536']
        mux = subprocess.Popen([
            'ffmpeg', '-nostdin', '-loglevel', 'error', *probe, '-i', 'pipe:0',
            '-map', '0:v', '-map', '0:a', '-c', 'copy', '-f', 'hls',
            '-hls_time', '1' if long_segments else '0.5', '-hls_list_size', '6', '-hls_delete_threshold', '3',
            '-hls_flags', 'delete_segments+temp_file+independent_segments',
            '-var_stream_map', 'v:0,agroup:sound a:0,agroup:sound,default:yes,language:en',
            '-master_pl_name', 'live.m3u8', 'track%v.m3u8'], cwd=folder, stdin=capture.stdout)
        capture.stdout.close()
        # Give the receiver a full initial playlist in 36 fps mode.
        minimum_segments = 6 if fps36 else 5
        for _ in range(150):
            if capture.poll() is not None or mux.poll() is not None:
                raise RuntimeError('Capture failed. Check Screen & System Audio Recording permission.')
            ready = len(list(folder.glob('track0*.ts'))) >= minimum_segments
            if not original:
                ready = ready and len(list(folder.glob('track1*.ts'))) >= minimum_segments
            if ready and (folder / 'live.m3u8').exists():
                yield capture, mux
                return
            time.sleep(.1)
        raise RuntimeError('Capture startup timed out')
    finally:
        for proc in (capture, mux):
            if proc and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


@contextlib.contextmanager
def publish(folder, host, ip):
    prefix = '/' + uuid.uuid4().hex + '/'

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_HEAD(self):
            path = self.path.partition('?')[0]
            name = path.removeprefix(prefix)
            if (self.client_address[0] != host or not path.startswith(prefix)
                    or not re.fullmatch(r'(?:live|track[01])(?:\.m3u8|[0-9]+\.ts)', name)):
                return self.send_error(404)
            try:
                data = (folder / name).read_bytes()
            except FileNotFoundError:
                return self.send_error(404)
            playlist = name.endswith('m3u8')
            # FFmpeg can round a half-second target to zero. HLS needs a positive integer.
            if playlist:
                data = data.replace(b'#EXT-X-TARGETDURATION:0', b'#EXT-X-TARGETDURATION:1')
            self.send_response(200)
            self.send_header('Content-Type', 'application/x-mpegURL' if playlist else 'video/mp2t')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            if self.command == 'GET':
                try:
                    self.wfile.write(data)
                    if not playlist:
                        self.server.last[name[5]] = name
                except ConnectionError:
                    pass

        do_GET = do_HEAD

    with http.server.ThreadingHTTPServer((ip, 0), Handler) as server:
        server.last = {}
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield server, f'http://{ip}:{server.server_port}{prefix}live.m3u8'
        finally:
            server.shutdown()


def mirror(host, seconds=0, stable=False, movie=False, original=False, balanced=False, fps36=False):
    c = Cast(host)
    session = None
    try:
        with tempfile.TemporaryDirectory(prefix='universal_cast-') as tmp, pipeline(Path(tmp), stable, movie, original, balanced, fps36) as procs, \
                publish(Path(tmp), host, c.ip) as (server, url):
            info = c.request('GET_STATUS')['status']
            app = next(iter(info.get('applications', [])), {})
            if app.get('appId') != 'CC1AD845':
                reply = c.request('LAUNCH', appId='CC1AD845', timeout=35)
                app = reply.get('status', {}).get('applications', [{}])[0]
            if app.get('appId') != 'CC1AD845':
                raise RuntimeError('TV could not launch Cast receiver')
            dst = app['transportId']
            session = app['sessionId']
            c.connect(dst)
            msg = c.request('LOAD', dst, timeout=25, media=dict(
                contentId=url, contentType='application/x-mpegURL', streamType='LIVE',
                hlsSegmentFormat='TS', hlsVideoSegmentFormat='MPEG2_TS'), autoplay=True)
            started = None
            last = {}
            updated = {}
            warned = set()
            deadline = time.monotonic() + 30
            while True:
                if any(p.poll() is not None for p in procs):
                    raise RuntimeError('Screen capture ended')
                status = next(iter(msg.get('status', [])), {})
                if status.get('media', {}).get('contentId', url) != url:
                    session = None
                    return
                state = status.get('playerState')
                now = time.monotonic()
                for key, label in [('0', 'video'), ('1', 'audio')]:
                    current = server.last.get(key)
                    if current != last.get(key):
                        updated[key] = now
                        if key in warned:
                            print(f'TV resumed fetching {label}.')
                            warned.remove(key)
                    elif started and now - updated.get(key, started) > 10 and key not in warned:
                        print(f'Warning: TV has stopped fetching {label}.')
                        warned.add(key)
                if state == 'PLAYING' and server.last:
                    if started is None:
                        print('Live playback started. Press Control-C to stop.')
                        started = now
                    if len(last) < 2 and len(server.last) == 2:
                        print('TV is receiving both video and audio.')
                    if last != server.last:
                        deadline = now + 20
                        last = server.last.copy()
                    if seconds and now-started >= seconds:
                        return
                if started and state in ('IDLE', None):
                    return
                if now > deadline or msg.get('type') != 'MEDIA_STATUS' or status.get('idleReason') == 'ERROR':
                    raise RuntimeError(f"TV stopped fetching live video ({msg.get('type')}, {status.get('idleReason')})")
                time.sleep(2)
                msg = c.request('GET_STATUS', dst)
    finally:
        if session:
            with contextlib.suppress(OSError):
                c.send('receiver', 'STOP', sessionId=session, requestId=c.seq+1)
        c.sock.close()


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    signal.signal(signal.SIGHUP, signal.default_int_handler)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', type=ipaddress.IPv4Address)
    parser.add_argument('--seconds', type=int, default=0)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--original', action='store_true', help='v1.0 timing, 24 fps and one-second segments')
    modes.add_argument('--balanced', action='store_true', help='30 fps with one-second segments and a 2.4 Mbps video target')
    modes.add_argument('--fps36', action='store_true', help='36 fps at up to 540p with one-second segments and a 2.4 Mbps video target')
    modes.add_argument('--movie', action='store_true', help='target 60 fps with one-second segments')
    modes.add_argument('--stable', action='store_true', help='use longer segments on unreliable Wi-Fi')
    args = parser.parse_args()
    try:
        host = args.host
        if not host:
            devices = [ip for ip, d in discover().items() if d.get('dial')]
            for n, ip in enumerate(devices, 1):
                print(n, ip)
            choice = input('TV number or Cast IPv4 address (blank cancels) ').strip()
            if not choice:
                raise SystemExit
            if choice.isdigit() and 1 <= int(choice) <= len(devices):
                choice = devices[int(choice)-1]
            host = ipaddress.IPv4Address(choice)
        print(f'Sharing the main screen and system audio with {host}. Control-C stops sharing.', flush=True)
        if args.original:
            print('Original v1.0 · 24 fps · stereo AAC · one-second segments')
        if args.balanced:
            print('Balanced · 30 fps target · stereo AAC · one-second segments')
        if args.fps36:
            print('36 fps target · up to 540p · stereo AAC · one-second segments')
        if args.movie:
            print('Movie Mode · 60 fps target · stereo AAC · longer buffer', flush=True)
        mirror(str(host), args.seconds, args.stable, args.movie, args.original, args.balanced, args.fps36)
    except KeyboardInterrupt:
        print('Sharing stopped.')
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.CalledProcessError) as err:
        raise SystemExit(str(err))
