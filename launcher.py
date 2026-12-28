"""One macOS menu for Universal Cast's existing senders."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
MODES = {
    "Original v1.0 — 24 fps, longer buffer": ("mirror.py", "--original"),
    "Balanced — 30 fps, longer buffer": ("mirror.py", "--balanced"),
    "36 fps — 540p, longer buffer": ("mirror.py", "--fps36"),
    "Native Cast — live desktop and audio": ("native_cast.py",),
    "Standard — 24 fps, lower memory use": ("mirror.py",),
    "Stable — 24 fps, extra buffering": ("mirror.py", "--stable"),
    "Movie Mode — 60 fps target": ("mirror.py", "--movie"),
    "WebRTC Preview — TV browser required": ("webrtc_cast.py",),
    "Cast a file — original audio": ("universal_cast.py",),
    "Cast a file — convert to stereo AAC": ("universal_cast.py", "--stereo"),
    "Sound test — play a spoken clip": ("universal_cast.py", "Cast.mp4"),
    "Native sync test — timer and beep": ("native_cast.py", "--test"),
}
PROTOCOLS = {
    "Automatic — try Google Cast first": "auto",
    "Google Cast": "cast",
    "DLNA": "dlna",
}

MENU = '''
on run argv
    set choices to items 4 thru -1 of argv
    set picked to choose from list choices with title "Universal Cast" with prompt (item 1 of argv) default items {item 1 of choices} OK button name (item 2 of argv) cancel button name (item 3 of argv)
    if picked is false then return ""
    return item 1 of picked
end run
'''

FILE_PICKER = '''
try
    return POSIX path of (choose file with prompt "Choose a video or audio file")
on error number -128
    return ""
end try
'''


def dialog(script, *args):
    result = subprocess.run(
        ["osascript", "-", *args], input=script, text=True,
        stdout=subprocess.PIPE, check=True,
    )
    return result.stdout.removesuffix("\n")


def command(mode):
    script, *options = MODES[mode]
    if script == "universal_cast.py":
        if options != ["Cast.mp4"]:
            path = dialog(FILE_PICKER)
            if not path:
                return None
            options.append(path)
        protocol = dialog(MENU, "How should the TV receive the file?", "Continue", "Back", *PROTOCOLS)
        if not protocol:
            return None
        options.extend(["--mode", PROTOCOLS[protocol]])
    return [sys.executable, "-u", str(ROOT / script), *options]


def main():
    prompt = "Choose a mode. Then select your TV in Terminal."
    while True:
        mode = dialog(MENU, prompt, "Continue", "Quit", *MODES)
        if not mode:
            return
        args = command(mode)
        if not args:
            continue
        print(f"\n{mode}\nPress Control-C to stop and return to the menu.", flush=True)
        if args[2].endswith("native_cast.py") and "--test" not in args:
            print("Sharing includes your main display, notifications and system audio.")
        # Keep the child in Terminal's foreground group so it receives Control-C
        # and can clean up its receiver, browser and temporary files.
        with subprocess.Popen(args, cwd=ROOT) as sender:
            try:
                code = sender.wait()
            except KeyboardInterrupt:
                sender.wait()
                prompt = "Session stopped. Choose another mode or quit."
            else:
                prompt = ("Choose a mode. Then select your TV in Terminal."
                          if code == 0 else
                          "Session ended. Check Terminal for details or try another mode.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except subprocess.CalledProcessError:
        raise SystemExit("Could not display the macOS picker.")
