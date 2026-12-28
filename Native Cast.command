#!/bin/zsh
cd "${0:A:h}" || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
echo 'Native Cast shares your main display and Mac audio, including notifications.'
echo 'Return here to choose your TV. Press Control-C to stop.'
exec python3 -u native_cast.py "$@"
