#!/usr/bin/env bash
# Open the voiceover recorder. Optional argument: a script (.txt/.md).
here="$(dirname "$(readlink -f "$0")")"
py="${FORGE_PYTHON:-$here/../.venv/bin/python}"
[ $# -gt 0 ] && set -- "$(readlink -f "$1")"
cd "$here" || exit 1
exec "$py" app.py "$@"
