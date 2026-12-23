#!/usr/bin/env bash
# Set up forge: Python environment, speech model, and a `forge` command in ~/.local/bin.
set -euo pipefail
here="$(dirname "$(readlink -f "$0")")"
missing=()
for c in python3 ffmpeg ffprobe curl unzip md5sum; do command -v "$c" >/dev/null || missing+=("$c"); done
if [ ${#missing[@]} -gt 0 ]; then echo "Please install first: ${missing[*]}" >&2; exit 1; fi
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || { echo "Python 3.11 or newer is required." >&2; exit 1; }
[ -d "$here/.venv" ] || python3 -m venv "$here/.venv"
"$here/.venv/bin/pip" install -q -r "$here/requirements.txt"
"$here/scripts/get-model.sh"
mkdir -p "$HOME/.local/bin"
ln -sfn "$here/forge" "$HOME/.local/bin/forge"
echo "Done. Try:  forge build $here/examples/hello --help   (make sure ~/.local/bin is on your PATH)"
