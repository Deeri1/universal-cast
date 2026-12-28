# Universal Cast

Universal Cast 1.0 is a lightweight macOS prototype for sharing your main screen with system audio over Google Cast. It also sends local files to Google Cast and DLNA receivers.

## Get started

1. Download the [v1.0 release](https://github.com/Deeri1/universal-cast/releases/tag/v1.0) and extract the ZIP.
2. Connect your Mac and receiver to the same network. Check that Python 3.9 or later is available with `python3 --version`.
3. For mirroring, install the Xcode Command Line Tools with `xcode-select --install` and FFmpeg with `brew install ffmpeg` if you use Homebrew. No Python packages are needed.
4. Open **Mirror Screen.command** for live sharing or **Universal Cast.command** for local files. The first mirror session compiles the Swift helper locally.

The prototype was tested on an Apple silicon Mac with a Philips TPM181HE. Live mirroring uses Google Cast only. DLNA support is limited to file playback.

## Mirror your Mac

Double-click **Mirror Screen.command**. Enter the TV number or its IPv4 address and press Return. Keep the Terminal window open. Press Control-C to stop. If prompted, allow Terminal under System Settings → Privacy & Security → Screen & System Audio Recording, then relaunch Terminal.

This shares the entire main display and system audio, including notifications. The microphone stays off. The Mac can still play audio locally. Use a trusted network and receiver. The stream travels over local HTTP with a random URL restricted to the TV IP. A short rolling buffer is removed on normal exit.

Live mode requires a Google Cast receiver, macOS 13+, Python 3.9+, FFmpeg and the Swift compiler for the initial build. Apple hardware encodes H.264 up to 1280 × 720 at 24 fps. FFmpeg packages separate video and 48 kHz stereo AAC tracks without re-encoding. Expect several seconds of delay. Protected playback may be blank or silent.

For a timed test, replace the example IP with your TV’s address and run `python3 mirror.py --host 192.0.2.10 --seconds 30` from this folder.

## Cast a file

Double-click **Universal Cast.command** on macOS. Select a sound test or file, choose a protocol and confirm the TV number in Terminal. Keep Terminal open during playback. Control-C requests a stop. Use the TV remote for volume and pause.

- **Original file** streams directly. H.264 video with stereo AAC in MP4 worked on the Philips TPM181HE.
- **Stereo AAC** uses FFmpeg to convert the first audio stream to 48 kHz stereo, copying the video into a temporary MP4 before playback. Allow space for a full copy. This does not fix unsupported video codecs.
- **Automatic** tries Google Cast first and can switch to DLNA if Cast fails before fetching data. Choose **DLNA** explicitly for silent playback or a failure after transfer begins.

From this directory, run `python3 universal_cast.py` for the spoken test or use the following commands with your own file and receiver address.

```sh
python3 universal_cast.py --host 192.0.2.10 --mode cast movie.mp4
python3 universal_cast.py --mode dlna --stereo movie.mp4
```

Requires Python 3.9+ and optionally FFmpeg. Discovery uses IPv4 SSDP. DIAL listings are candidates and may lack Google Cast. Enter the IP manually for Cast-only receivers missing from the list. DLNA requires a discovery response. Some Cast TVs need internet access to start their receiver.

Use a trusted network and confirm the target. Playback may replace an existing session. The sender does not authenticate TV certificates. The temporary HTTP server streams the selected file unencrypted at a random path and accepts requests only from the chosen IP. File mode only shares the selected file.
