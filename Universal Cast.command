#!/bin/zsh
cd "${0:A:h}" || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
choice=$(osascript -e 'button returned of (display dialog "Choose playback. Stereo AAC prepares a temporary copy with converted audio." buttons {"Sound test", "Stereo AAC", "Original file"} default button "Original file" with title "Universal Cast")') || exit
args=()
if [[ "$choice" != "Sound test" ]]; then
    media=$(osascript -e 'POSIX path of (choose file with prompt "Choose a video or audio file")') || exit
    [[ "$choice" == "Stereo AAC" ]] && args+=(--stereo)
    args+=("$media")
fi
protocol=$(osascript -e 'button returned of (display dialog "Choose how to connect to the TV." buttons {"DLNA", "Google Cast", "Automatic"} default button "Automatic" with title "Universal Cast")') || exit
case "$protocol" in
    DLNA) args+=(--mode dlna) ;;
    "Google Cast") args+=(--mode cast) ;;
esac
python3 universal_cast.py "${args[@]}"
