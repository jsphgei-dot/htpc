#!/bin/bash
# Runs the HTPC Suite window from this checkout until Ctrl+C then brings back the installed tray app
# Usage: linux/dev-gui.sh [htpc_suite.py options]
set -euo pipefail

here=$(cd "$(dirname "$0")/.." && pwd)
python=python3
[ -x "$HOME/.local/share/htpc-suite/venv/bin/python3" ] && python=$HOME/.local/share/htpc-suite/venv/bin/python3

# The installed tray app holds the single copy lock so it stops first
restart=0
if pids=$(pgrep -u "$USER" -f 'htpc_suite[.]py'); then
    restart=1
    kill $pids
    for _ in $(seq 20); do
        pgrep -u "$USER" -f 'htpc_suite[.]py' >/dev/null || break
        sleep 0.25
    done
fi
bring_back() {
    if [ "$restart" = 1 ] && [ -x "$HOME/.local/bin/htpc-suite" ]; then
        setsid -f "$HOME/.local/bin/htpc-suite" --hidden >/dev/null 2>&1
    fi
}
trap bring_back EXIT

"$python" "$here/shared/suite/htpc_suite.py" "$@"
