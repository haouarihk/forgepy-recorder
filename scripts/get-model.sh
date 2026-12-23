#!/usr/bin/env bash
# Download the small English Vosk model (about 40 MB) used to follow your reading.
set -euo pipefail
dest="$(dirname "$(readlink -f "$0")")/../recorder/models/vosk-small-en-us-0.15"
[ -d "$dest/vosk-model-small-en-us-0.15/am" ] && exit 0
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
curl -fL -o "$tmp/model.zip" https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip
echo "09ab50ccd62b674cbaa231b825f9c1cb  $tmp/model.zip" | md5sum -c -
mkdir -p "$dest"; unzip -q "$tmp/model.zip" -d "$dest"
