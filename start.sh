#!/usr/bin/env sh
set -eu
umask 077
cd "$(dirname "$0")"
unset PYTHONHOME PYTHONPATH
export PYTHONUTF8=1 PYTHONNOUSERSITE=1 PYTHONUNBUFFERED=1
if [ -f vendor/python/bin/python3.12 ]; then
    exec ./vendor/python/bin/python3.12 start.py "$@"
fi
if [ -n "${PYTHON:-}" ]; then
    exec "$PYTHON" start.py "$@"
fi
for python in python3.12 python3.13 python3.14 python3; do
    if command -v "$python" >/dev/null 2>&1 && "$python" -c 'import sys; sys.exit(sys.version_info < (3,12))' 2>/dev/null; then
        exec "$python" start.py "$@"
    fi
done
if command -v uv >/dev/null 2>&1; then
    exec uv run --no-project --python 3.12 start.py "$@"
fi
echo 'Нужен Python 3.12+ с venv или uv. В архиве Lite интерпретатор уже есть.' >&2
exit 1
