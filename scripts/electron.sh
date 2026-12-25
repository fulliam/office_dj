# Sourced by Start.command after Python is available.
version=45.8.2
file="electron-v$version-darwin-x64.zip"
digest=5f24b6b10fdc4c40ca1ff4927cc4f7f29a3743f63230a4970d10c282f5b8ab2f
cache="$HOME/Library/Caches/DJ-kuca"
executable="Electron.app/Contents/MacOS/Electron"
app="$PWD/.runtime/electron-$version/$executable"

# Full installations already have Electron. Lite copies share one version per Mac.
if [[ ! -f ".runtime/electron-$version.ready" || ! -x "$app" ]]; then
    mkdir -p "$cache"
    folder="$cache/electron-$version"
    app="$folder/$executable"
    if [[ ! -x "$app" || ! -f "$folder/.ready" ]]; then
        tmp=$(mktemp -d "$cache/setup.XXXXXXXX")
        trap 'rm -rf "$tmp"' EXIT
        archive="vendor/$file"
        if [[ ! -f "$archive" ]]; then
            echo "Первая установка Electron $version. Загрузка с GitHub…"
            archive="$tmp/$file"
            url="https://github.com/electron/electron/releases/download/v$version/$file"
            if ! curl -q --proto '=https' --proto-redir '=https' --fail --location --retry 2 \
                --connect-timeout 15 --max-time 900 --output "$archive" "$url"; then
                echo "Загрузка не удалась. Можно положить $file в vendor и повторить запуск."
                exit 1
            fi
        fi
        echo "Проверяю архив Electron…"
        if [[ "$(shasum -a 256 < "$archive" | cut -d ' ' -f 1)" != "$digest" ]]; then
            echo 'Контрольная сумма Electron не совпала. Установка отменена.'
            exit 1
        fi
        ditto -x -k "$archive" "$tmp/unpacked"
        [[ -x "$tmp/unpacked/$executable" ]] || { echo 'В архиве не найден Electron.'; exit 1; }
        touch "$tmp/unpacked/.ready"
        # Only publish a complete installation. Never replace a running .app.
        "$python" - "$tmp/unpacked" "$folder" <<'PY'
import os
import sys
from pathlib import Path
source, destination = map(Path, sys.argv[1:])
try:
    os.rename(source, destination)
except OSError:
    if not (destination / '.ready').is_file():
        raise SystemExit(f'Неполный кэш Electron: {destination}. Проверьте папку кэша.')
PY
        rm -rf "$tmp"
        trap - EXIT
    fi
fi
[[ -x "$app" ]] || { echo "Не найден исполняемый файл $app"; exit 1; }
