# Keep the installed modules in sync with the lockfile, including after an update.
modules=player/node_modules
if [[ ! -s "$modules/hls.js/dist/hls.min.js" || ! -f "$modules/@ghostery/adblocker/package.json" ]] ||
    ! cmp -s player/package-lock.json "$modules/.office-dj-lock"; then
    if ! command -v npm >/dev/null; then
        echo 'Для первой установки из исходников требуется Node.js с npm.'
        exit 1
    fi
    npm ci --prefix player --ignore-scripts --no-audit --no-fund
    cp player/package-lock.json "$modules/.office-dj-lock"
fi

list=player/filter/easylist.txt
if [[ ! -s "$list" ]]; then
    if curl -q --proto '=https' --proto-redir '=https' --fail --silent --show-error --location \
        --connect-timeout 5 --max-time 15 --output "$list.tmp" https://easylist.to/easylist/easylist.txt &&
        grep -q '^\[Adblock' "$list.tmp"; then
        mv "$list.tmp" "$list"
    else
        rm -f "$list.tmp"
        echo 'EasyList недоступен. Плеер использует встроенный фильтр.'
    fi
fi
