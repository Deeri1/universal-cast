# Universal Cast

Universal Cast is a lightweight macOS prototype for sharing your main screen with system audio over Google Cast. It also sends local files to Google Cast and DLNA receivers.

## Get started

1. Download the [latest release](https://github.com/Deeri1/universal-cast/releases/latest) and extract the ZIP.
2. Connect your Mac and receiver to the same network. Check that Python 3.9 or later is available with `python3 --version`.
3. For mirroring, install the Xcode Command Line Tools with `xcode-select --install` for the initial Swift build. Native Cast requires Google Chrome in Applications. Standard and Movie modes also need FFmpeg (Homebrew users can run `brew install ffmpeg`). No Python packages are needed.
4. Open **Native Cast.command** for native mirroring, **Mirror Screen.command** for standard sharing or **Universal Cast.command** for local files. The first mirror session compiles the Swift helper locally.

The prototype was tested on an Apple silicon Mac with a Philips TPM181HE. The main mirroring modes use Google Cast. DLNA supports file playback. An experimental WebRTC option works between compatible browsers.

## Native Cast · v1.2

1. Double-click **Native Cast.command**. A temporary Chrome window opens for discovery. Leave the Chrome chooser alone and return to Terminal to choose your TV by number.
2. The window minimizes once the TV connects. Share only on a trusted network. Your entire main display, notifications and system audio are included. The microphone stays off.
3. Press Control-C in Terminal to stop. This closes the isolated Chrome profile. The launcher also stops capture when Chrome reports a lost route.

Native Cast uses Chrome’s built-in tab mirroring protocol. No browser or extra app is needed on the TV. The Mac capture helper sends H.264 and stereo AAC together to a local tab through an inherited pipe. The tab plays both on one clock and skips forward together if the buffer grows. This avoids FFmpeg, a LAN media server and HLS segment files. Chrome still decodes and re-encodes the stream and uses additional memory. Standard mode is a lighter option for Macs with limited RAM.

Use macOS 13+, Python 3.9+, current Chrome and the Xcode Command Line Tools. Allow local network access for Chrome and Screen & System Audio Recording for the launching app if prompted. The sender uses Chrome’s experimental Cast controls. If discovery or playback fails, close the launcher and use **Mirror Screen.command**. It supports manual IP entry.

Run `python3 native_cast.py --test` for a 24-second timer and beep check without desktop capture. For a timed desktop session use `python3 native_cast.py --name "Living Room" --seconds 30`, substituting your TV’s exact name.

The Philips TPM181HE launched Chrome Mirroring. Both the timer and a separate Mac app’s desktop flash and beep were confirmed in sync by the viewer. End-to-end latency has not been measured. Run `python3 -m unittest discover -s tests` for the offline checks.

## Standard mirroring

Double-click **Mirror Screen.command**. Enter the TV number or its IPv4 address and press Return. Keep the Terminal window open. Press Control-C to stop. If prompted, allow Terminal under System Settings → Privacy & Security → Screen & System Audio Recording, then relaunch Terminal.

This shares the entire main display and system audio, including notifications. The microphone stays off. The Mac can still play audio locally. Use a trusted network and receiver. The stream travels over local HTTP with a random URL restricted to the TV IP. A short rolling buffer is removed on normal exit.

Live mode requires a Google Cast receiver, macOS 13+, Python 3.9+, FFmpeg and the Swift compiler for the initial build. Apple hardware encodes H.264 up to 1280 × 720 at 24 fps. FFmpeg packages separate video and 48 kHz stereo AAC tracks without re-encoding. Expect several seconds of delay. Protected playback may be blank or silent.

Mirroring defaults to half-second segments. If playback stutters on a busy network, run `python3 mirror.py --stable` to use one-second segments. Both modes keep the same resolution, frame rate and stereo audio format.

### Movie Mode

Double-click **Movie Mode.command** or run `python3 mirror.py --movie` for 50 or 60 fps sources. This targets 60 fps at up to 720p with one-second segments, a 5 Mbps video target and the same stereo AAC audio. Expect extra delay and higher bandwidth. Use the regular launcher if the TV struggles to decode the stream. Lower frame rate sources repeat frames. For a compatible local movie, **Universal Cast.command** keeps the original frame rate and avoids capturing the display.

For a timed test, replace the example IP with your TV’s address and run `python3 mirror.py --host 192.0.2.10 --seconds 30` from this folder.

## WebRTC Preview

This is a separate browser-to-browser path for TVs with an accessible web browser. It needs no TV installation. The standard Google Cast media player cannot run this receiver page. Seeing a TV in discovery does not confirm browser support.

1. Connect the Mac and TV to the same trusted network. Open **WebRTC Preview.command** and select the TV. If it is missing, enter its IPv4 address.
2. On the TV, open the exact **TV browser** URL printed in Terminal, including the port. The TV needs a modern browser with JavaScript, WebRTC and an address bar.
3. On the Mac, Chrome opens the local sender page. Select **Test pattern** first. This generates motion and a short beep every two seconds without capturing the screen. If the TV asks, select **Play with sound**.
4. For a fresh session, press Control-C, relaunch and reopen the pages. Choose **Share screen or tab** on the Mac. For audio, choose a Chrome tab and enable tab audio. Screen or window audio availability depends on the browser and OS. Use Movie Mode for native Mac system audio.
5. Press **Stop** on the sender or Control-C in Terminal. Keep both pages open during playback. Each launch supports one session.

The Python server exchanges WebRTC connection details over local HTTP. The sender page is loopback-only and the TV page accepts the selected IPv4 address only. Use a private, trusted network because signaling is unauthenticated. No cloud signaling service, STUN server or TURN relay is configured. Client isolation, blocked local connections or incompatible codecs can prevent playback. No browser on the TV? Use one of the Google Cast modes.

### What was tested

Movie Mode sent a 1112 × 720 H.264 stream with 60 encoded frames per second and 48 kHz stereo AAC to a Philips TPM181HE. The TV reported playback with audio selected. This verifies the supplied stream, not the physical panel refresh rate or perceived sync. WebRTC Preview was tested between two local Chrome pages with video and audio. WebRTC playback on the Philips remains unverified.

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
