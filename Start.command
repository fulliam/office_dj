#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
export PYTHONFAULTHANDLER=1
logdir="$HOME/Library/Logs/DJ-kuca"
if [[ "$(uname -s)" != Darwin ]]; then
    logdir="${XDG_STATE_HOME:-$HOME/.local/state}/DJ-kuca"
fi
logfile="$logdir/startup.log"
if ! mkdir -p "$logdir" || ! touch "$logfile"; then
    exec /bin/sh ./start.sh "$@"
fi
if [[ $(wc -c < "$logfile") -gt 5242880 ]]; then
    mv -f "$logfile" "$logdir/previous.log"
fi
printf 'Журнал: %s\n' "$logfile"
printf '\n[%s] %s · %s %s\n' "$(date '+%F %T')" "$0" "$(uname -s)" "$(uname -m)" >> "$logfile"
/bin/sh ./start.sh "$@" 2>&1 | tee -a "$logfile"
