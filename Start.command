#!/bin/bash
set -eEuo pipefail
# Keep a private log even when installation fails before Python starts.
umask 077
if [[ -z "${DJ_LOG_ACTIVE:-}" ]]; then
    logdir="$HOME/Library/Logs/DJ-kuca"
    printf '[DJ kuca] Старт %s · %s\n' "$(date '+%F %T')" "$0"
    if mkdir -p "$logdir" && touch "$logdir/startup.log"; then
        logfile="$logdir/startup.log"
        if [[ $(wc -c < "$logfile") -gt 5242880 ]]; then
            mv -f "$logfile" "$logdir/previous.log"
        fi
        export DJ_LOG_ACTIVE=1
        printf 'Журнал: %s\n' "$logfile"
        exec > >(tee -a "$logfile") 2>&1
    else
        echo 'Не удалось записать журнал. Вывод останется в Терминале.'
    fi
fi
export PYTHONUNBUFFERED=1 PYTHONFAULTHANDLER=1 DJ_DEBUG=1
trap 'rc=$?; printf "[СБОЙ] %s, строка %s, код %s\n" "$0" "$LINENO" "$rc" >&2' ERR
printf '\n[%s] %s · %s %s\n' "$(date '+%F %T')" "$0" "$(uname -s)" "$(uname -m)"
cd "$(dirname "$0")"
umask 077
if [[ "$(uname -s)" != Darwin || "$(uname -m)" != x86_64 ]]; then
    echo 'Этот комплект предназначен для Intel Mac с macOS 13 или новее.'
    exit 1
fi
unset PYTHONHOME PYTHONPATH
export PYTHONNOUSERSITE=1

mkdir -p .runtime
echo "[1/4] Подготовка Python и Telegram"
source scripts/python.sh
echo "[2/4] Подготовка зависимостей плеера"
source scripts/player.sh
echo "[3/4] Проверка Electron для Intel Mac"
source scripts/electron.sh

if [[ "${1:-}" == --check ]]; then
    echo "Проверка завершена. Electron $version и Python готовы."
    exit 0
fi
echo "[4/4] Запуск плеера"
exec "$python" -u -X faulthandler app/launch.py "$app" "$@"
