"""Use Google Chrome's native Cast sender in an isolated macOS profile."""

import argparse
import base64
import contextlib
import fcntl
import json
import os
import select
import signal
import subprocess
import tempfile
import time
from pathlib import Path

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


class Chrome:
    def __init__(self, profile):
        if not Path(CHROME).is_file():
            raise RuntimeError(
                "Install Google Chrome in Applications or use Mirror Screen.command."
            )
        self.sinks = []
        self.session = None
        self.seq = 0
        self.buf = bytearray()
        # The control channel is an inherited pipe. Never open a debugging port.
        read, self.tx = os.pipe()
        self.rx, write = os.pipe()
        extra = fcntl.fcntl(read, fcntl.F_DUPFD_CLOEXEC, 5)
        os.close(read)
        read = extra
        try:
            self.pid = os.posix_spawn(
                CHROME,
                [
                    CHROME,
                    "--user-data-dir=" + profile,
                    "--remote-debugging-pipe",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-extensions",
                    "--disable-sync",
                    "--disable-default-apps",
                    "--disable-background-networking",
                    "--renderer-process-limit=2",
                    "--disable-background-timer-throttling",
                    "--window-size=1150,860",
                    "about:blank",
                ],
                os.environ,
                file_actions=[
                    (os.POSIX_SPAWN_DUP2, read, 3),
                    (os.POSIX_SPAWN_DUP2, write, 4),
                    (os.POSIX_SPAWN_OPEN, 2, os.devnull, os.O_WRONLY, 0),
                ],
            )
        except OSError:
            os.close(self.tx)
            os.close(self.rx)
            raise
        finally:
            os.close(read)
            os.close(write)

    def recv(self, deadline):
        while b"\0" not in self.buf:
            if not select.select(
                [self.rx], [], [], max(0, deadline - time.monotonic())
            )[0]:
                raise TimeoutError("Chrome timed out")
            chunk = os.read(self.rx, 65536)
            if not chunk:
                raise ConnectionError("Chrome closed")
            self.buf.extend(chunk)
        raw, _, self.buf = self.buf.partition(b"\0")
        msg = json.loads(raw)
        if msg.get("method") == "Cast.sinksUpdated":
            self.sinks = msg["params"]["sinks"]

        if msg.get("method") == "Cast.issueUpdated" and msg["params"].get(
            "issueMessage"
        ):
            print(msg["params"]["issueMessage"], flush=True)
        return msg

    def call(self, method, **params):
        self.seq += 1
        data = {"id": self.seq, "method": method, "params": params}
        if self.session and not method.startswith(("Browser.", "Target.")):
            data["sessionId"] = self.session
        buf = json.dumps(data).encode() + b"\0"
        while buf:
            buf = buf[os.write(self.tx, buf) :]
        deadline = time.monotonic() + (3 if method == "Browser.close" else 25)
        while True:
            msg = self.recv(deadline)
            if msg.get("id") == self.seq:
                if "error" in msg:
                    raise RuntimeError(msg["error"]["message"])
                return msg.get("result", {})

    def attach(self):
        for _ in range(40):
            pages = self.call("Target.getTargets")["targetInfos"]
            page = next((p for p in pages if p["type"] == "page"), None)
            if page:
                break
            self.wait(0.1)
        else:
            raise RuntimeError("Chrome did not create its sender tab.")
        self.page_id = page["targetId"]
        self.session = self.call(
            "Target.attachToTarget", targetId=page["targetId"], flatten=True
        )["sessionId"]
        self.call(
            "Page.navigate",
            url=Path(__file__).with_name("native.html").resolve().as_uri(),
        )
        for _ in range(40):
            self.wait(0.1)
            if evaluate(self, "typeof desktop==='function'").get("value"):
                break
        else:
            raise RuntimeError("Could not open native.html.")
        self.call("Cast.enable")
        # Opening the Cast chooser triggers Bonjour discovery on macOS.
        self.call(
            "Runtime.evaluate",
            expression="new PresentationRequest('cast:0F5096E8').start().catch(()=>{})",
            userGesture=True,
        )

    def wait(self, seconds):
        end = time.monotonic() + seconds
        with contextlib.suppress(TimeoutError):
            while time.monotonic() < end:
                self.recv(end)

    def close(self):
        with contextlib.suppress(OSError, RuntimeError):
            self.call("Browser.close")
        os.close(self.rx)
        os.close(self.tx)
        for _ in range(50):
            if os.waitpid(self.pid, os.WNOHANG)[0]:
                return
            time.sleep(0.1)
        os.kill(self.pid, signal.SIGTERM)
        os.waitpid(self.pid, 0)


@contextlib.contextmanager
def chrome():
    with tempfile.TemporaryDirectory(prefix="uc-chrome-") as folder:
        c = Chrome(folder)
        try:
            c.attach()
            yield c
        finally:
            c.close()


def evaluate(c, expression):
    reply = c.call(
        "Runtime.evaluate", expression=expression, userGesture=True, awaitPromise=True
    )
    if "exceptionDetails" in reply:
        raise RuntimeError(reply["result"].get("description", "Chrome page failed"))
    return reply["result"]


def active(c, name):
    return any(s["name"] == name and s.get("session") for s in c.sinks)


def desktop(c, name, end):
    binary = Path(__file__).with_name(".capture")
    source = binary.with_name("Capture.swift")
    if not binary.exists() or binary.stat().st_mtime < source.stat().st_mtime:
        subprocess.run(
            [
                "swiftc",
                "-suppress-warnings",
                "-O",
                "-parse-as-library",
                str(source),
                "-o",
                str(binary),
            ],
            check=True,
        )
    target = evaluate(c, "desktop()")["objectId"]
    proc = subprocess.Popen([binary, "--native", str(c.pid)], stdout=subprocess.PIPE)
    try:
        last_frame = 0
        progress = time.monotonic()
        while time.monotonic() < end:
            if not active(c, name):
                raise RuntimeError("Native Cast disconnected.")
            if not select.select([proc.stdout], [], [], 5)[0]:
                raise RuntimeError("Capture stalled")
            block = os.read(proc.stdout.fileno(), 131072)
            if not block:
                raise RuntimeError(
                    "Capture ended. Check Screen & System Audio Recording permission."
                )
            result = c.call(
                "Runtime.callFunctionOn",
                objectId=target,
                returnByValue=True,
                functionDeclaration="function(b){return this.push(b)}",
                arguments=[{"value": base64.b64encode(block).decode()}],
            )
            if "exceptionDetails" in result:
                raise RuntimeError(
                    result["result"].get("description", "Chrome decoder failed")
                )
            frames = result["result"]["value"]
            if frames > last_frame:
                if not last_frame:
                    print("Desktop video and system audio started.", flush=True)
                last_frame, progress = frames, time.monotonic()
            elif time.monotonic() - progress > 6:
                raise RuntimeError(
                    "Chrome playback stalled. Try Mirror Screen.command."
                )
    finally:
        proc.terminate()
        proc.wait()
        proc.stdout.close()


def run(name, seconds, test):
    with chrome() as c:
        print("Looking for Cast TVs…")
        c.wait(3)
        if not c.sinks:
            c.wait(6)
        if not c.sinks:
            raise RuntimeError(
                "No Cast TVs found. Check local network access in Chrome."
            )
        if not name:
            for i, sink in enumerate(c.sinks, 1):
                print(i, sink["name"])
            choice = input("Select a TV number (blank cancels) ").strip()
            if not choice:
                return
            if not choice.isdigit() or not 1 <= int(choice) <= len(c.sinks):
                raise ValueError("Invalid TV number")
            name = c.sinks[int(choice) - 1]["name"]
        if sum(s["name"] == name for s in c.sinks) != 1:
            raise RuntimeError("Expected exactly one TV with that name")
        if active(c, name):
            raise RuntimeError(
                "The TV is already casting. Stop the existing session first."
            )
        c.call("Cast.startTabMirroring", sinkName=name)
        try:
            for _ in range(20):
                if active(c, name):
                    break
                c.wait(0.1)
            else:
                raise RuntimeError("Chrome did not confirm the mirroring route.")
            print("Native Cast connected to", name, "· Control-C to stop.", flush=True)
            if test:
                evaluate(c, "check()")
                c.wait(seconds or 24)
            else:
                window = c.call("Browser.getWindowForTarget", targetId=c.page_id)
                c.call(
                    "Browser.setWindowBounds",
                    windowId=window["windowId"],
                    bounds={"windowState": "minimized"},
                )
                desktop(
                    c, name, time.monotonic() + seconds if seconds else float("inf")
                )
        finally:
            with contextlib.suppress(OSError, RuntimeError):
                c.call("Cast.stopCasting", sinkName=name)


if __name__ == "__main__":
    signal.signal(signal.SIGHUP, signal.default_int_handler)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name")
    parser.add_argument("--seconds", type=int, default=0)
    parser.add_argument(
        "--test",
        action="store_true",
        help="cast a timer and sync beep without sharing your desktop",
    )
    args = parser.parse_args()
    try:
        run(args.name, args.seconds, args.test)
    except (KeyboardInterrupt, EOFError):
        print("Stopped.")
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as err:
        raise SystemExit(str(err))
