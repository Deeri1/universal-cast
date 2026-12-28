#!/bin/zsh
cd "${0:A:h}" || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
echo 'Universal Cast will share your main display and Mac audio, including notifications.'
echo 'Choose a trusted TV. Press Control-C to stop.'
exec python3 -u mirror.py "$@"
