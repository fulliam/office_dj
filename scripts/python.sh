# A Lite release can include a portable interpreter. A fresh clone uses a venv.
if [[ -f vendor/python-mac.tar.gz ]]; then
    python=.runtime/python/bin/python3.12
    if [[ ! -f .runtime/python-3.12.16.ready || ! -x "$python" ]]; then
        echo 'c6383b7e07bfda82bde259e716b1a66b57e794601bc883c4a60a14d5685fa995  vendor/python-mac.tar.gz' | shasum -a 256 -c -
        tar -xzf vendor/python-mac.tar.gz -C .runtime
        touch .runtime/python-3.12.16.ready
    fi
else
    python=.venv/bin/python
    if [[ ! -x "$python" ]]; then
        interpreter=${PYTHON:-python3.12}
        if ! command -v "$interpreter" >/dev/null; then
            echo 'Установите Python 3.12 или задайте путь к нему в PYTHON.'
            exit 1
        fi
        "$interpreter" -m venv .venv
    fi
fi

"$python" -c 'import sqlite3,sys
if sys.version_info < (3, 12) or sqlite3.sqlite_version_info < (3, 37):
    sys.exit("Требуются Python 3.12+ и SQLite 3.37+")'

if ! cmp -s requirements.txt .runtime/requirements.txt || ! "$python" -c 'import telegram, dotenv' 2>/dev/null; then
    if [[ -d vendor/wheels ]]; then
        "$python" -m pip install --isolated --disable-pip-version-check --no-index \
            --find-links vendor/wheels -r requirements.txt
    else
        "$python" -m pip install --disable-pip-version-check -r requirements.txt
    fi
    cp requirements.txt .runtime/requirements.txt
fi
