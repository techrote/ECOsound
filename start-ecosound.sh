#!/bin/sh
set -u
ecosound_dir=${0%/*}
if [ "$ecosound_dir" = "$0" ]; then ecosound_dir=.; fi
ECOSOUND_ROOT=$(CDPATH= cd -- "$ecosound_dir" && pwd) || exit 2
if [ ! -f "$ECOSOUND_ROOT/scripts/bootstrap.py" ]; then
    echo 'ECOSOUND is incomplete: scripts/bootstrap.py is missing. Extract the complete owner ZIP again.' >&2
    exit 2
fi
if [ -n "${ECOSOUND_PYTHON:-}" ]; then
    if [ ! -x "$ECOSOUND_PYTHON" ]; then
        echo "ECOSOUND_PYTHON is not an executable Python: $ECOSOUND_PYTHON" >&2
        exit 3
    fi
    exec "$ECOSOUND_PYTHON" "$ECOSOUND_ROOT/scripts/bootstrap.py" "$@"
fi
if [ -x "$ECOSOUND_ROOT/.venv/bin/python" ]; then
    exec "$ECOSOUND_ROOT/.venv/bin/python" "$ECOSOUND_ROOT/scripts/bootstrap.py" "$@"
fi
for ecosound_python in python3 python; do
    if command -v "$ecosound_python" >/dev/null 2>&1 && "$ecosound_python" -c 'import sys; sys.exit(not ((3,11) <= sys.version_info[:2] <= (3,14)))' >/dev/null 2>&1; then
        exec "$ecosound_python" "$ECOSOUND_ROOT/scripts/bootstrap.py" "$@"
    fi
done
echo 'ECOSOUND could not find Python 3.11-3.14. Install Python 3.12 with its venv/pip support, then run this file again.' >&2
exit 3
