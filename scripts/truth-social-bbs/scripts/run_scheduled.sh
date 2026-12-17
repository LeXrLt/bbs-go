#!/bin/sh
# Cron entry point. No credentials in the command line or crontab.
set -eu
umask 077
PATH="${PATH:-/usr/bin:/bin}:/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin"
export PATH
here=$(CDPATH='' cd -P "$(dirname "$0")" && pwd)
config=${TRUTH_CONFIG:-"$HOME/.config/truth-social-bbs/config.json"}
if [ "$#" -eq 0 ]; then
    set -- run --limit 20
fi
exec python3 "$here/truth_bbs.py" --config "$config" "$@"
