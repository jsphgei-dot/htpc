#!/usr/bin/env bash
# Writes a snapshot of this laptop's couch stack into the private htpc-notes repo beside this checkout, so the docs can be checked
# against what's installed. Records names and versions only, with no addresses, serial numbers, Wi-Fi names or Steam IDs
set -u
HERE=$(dirname "$(readlink -f "$0")")
OUT="$HERE/../../htpc-notes/inventory-snapshot.md"
[ -d "$(dirname "$OUT")/.git" ] || { echo "inventory.sh: clone htpc-notes beside this checkout first" >&2; exit 1; }

section() { printf '\n## %s\n\n```\n' "$1"; }
end() { printf '```\n'; }

{
  printf '# Inventory snapshot\n\nGenerated %s by `linux/inventory.sh`. Do not edit by hand.\n' "$(date +%F)"

  section "Hardware (summary)"
  printf '%s %s, %s\n' "$(cat /sys/class/dmi/id/sys_vendor)" "$(cat /sys/class/dmi/id/product_name)" "$(lscpu | sed -n 's/^Model name: *//p')"
  printf 'Controllers connected: %s\n' "$(grep -h '^N: Name=' /proc/bus/input/devices | sed 's/^N: Name=//; s/"//g' | grep -iE 'controller|gamepad|8bitdo|xbox|dualsense|dualshock' | sort -u | paste -sd ',' | sed 's/,/, /g')"
  end

  section "OS"
  rpm-ostree status --booted | sed -n 's/^ *Version: */Bazzite /p'
  printf 'Kernel: %s\n' "$(uname -r)"
  rpm-ostree status --booted --json | python3 -c 'import json,sys; d=json.load(sys.stdin)["deployments"][0]; p=d.get("requested-packages") or []; print("Layered packages:", ", ".join(p) if p else "none")'
  end

  section "Kernel arguments (non default)"
  rpm-ostree kargs 2>/dev/null | tr ' ' '\n' | grep -vE '^(BOOT_IMAGE|root|rw|ostree|rhgb|quiet|rootflags|splash|vconsole\.keymap)=?' | sort -u
  end

  section "Custom udev rules"
  ls /etc/udev/rules.d 2>/dev/null | grep -vE '^70-'
  end

  section "Displays (connected outputs, current mode; varies by setup)"
  kscreen-doctor -o 2>/dev/null | sed 's/\x1b\[[0-9;]*m//g' | awk '
    /^Output:/ { name=$3 }
    /connected/ && !/disconnected/ { conn[name]=1 }
    /\*/ { for (i=1;i<=NF;i++) if ($i ~ /\*/) { m=$i; sub(/^[0-9]+:/,"",m); gsub(/[*!]/,"",m); mode[name]=m } }
    END { for (n in conn) print n ": " (mode[n] ? mode[n] : "unknown") }'
  end

  section "Audio outputs (* = default)"
  wpctl status 2>/dev/null | sed -n '/Audio/,/Video/p' | sed -n '/Sinks:/,/Sources:/p' | grep -E '^\s*│\s+\*?\s*[0-9]+\.' | sed -E 's/^[│ ]+//; s/^([0-9]+)\. /  /; s/^\* *[0-9]+\. /* /; s/ \[vol:.*//'
  end

  section "Steam non Steam shortcuts"
  for f in "$HOME"/.local/share/Steam/userdata/*/config/shortcuts.vdf; do
    [ -f "$f" ] || continue
    python3 - "$f" "$HERE/../shared/suite" <<'EOF'
import collections, os, re, sys
sys.path.insert(0, sys.argv[2])
import vdf
games = collections.Counter()
with open(sys.argv[1], "rb") as f:
    shortcuts = vdf.loads(f.read()).get("shortcuts", {}).values()
for s in shortcuts:
    get = lambda k: str(s.get(k, s.get(k.lower(), ""))).strip('"')
    name, exe, val = get("AppName"), get("Exe"), str(s.get("LaunchOptions", ""))
    if "/Emulation/roms/" in exe + val:
        games[os.path.basename(exe.split('"')[0])] += 1
    else:
        ids = re.findall(r'(?<![-\w.])([A-Za-z][\w-]*(?:\.[\w-]+){2,})', val)
        target = "flatpak " + ids[-1] if exe.endswith("/flatpak") and ids else exe.replace(os.path.expanduser("~"), "~")
        print(f"{name}: {target}")
if games:
    print(f"ROM games: {sum(games.values())} ({', '.join(f'{n} {c}' for n, c in sorted(games.items()))})")
EOF
  done
  end

  section "Flatpak apps"
  flatpak list --app --columns=application,version 2>/dev/null | sort
  end

  section "Homebrew formulae (top level)"
  brew leaves 2>/dev/null | tr '\n' ' '; echo
  end

  section "Decky Loader plugins"
  for p in "$HOME"/homebrew/plugins/*/; do
    [ -d "$p" ] || continue
    printf '%s %s\n' "$(basename "$p")" "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("version",""))' "$p/package.json" 2>/dev/null)"
  done
  end

  section "Custom systemd units"
  echo "User:"; ls "$HOME/.config/systemd/user" 2>/dev/null | grep -E '\.(service|path|timer)$' | sed 's/^/  /'
  echo "System (/etc/systemd/system):"; find /etc/systemd/system -maxdepth 1 -type f -name '*.*' 2>/dev/null | xargs -r -n1 basename | sed 's/^/  /'
  echo "Enabled remote access services:"
  for u in sshd.service tailscaled.service; do printf '  %s: %s\n' "$u" "$(systemctl is-enabled "$u" 2>/dev/null)"; done
  printf '  krdpserver (user): %s\n' "$(systemctl --user is-enabled app-org.kde.krdpserver.service 2>/dev/null)"
  end

  section "Scripts in ~/.local/bin"
  for f in "$HOME"/.local/bin/*; do
    case "$(basename "$f")" in claude) continue ;; esac  # dev tool, not part of the couch stack
    [ -f "$f" ] || continue
    if [ -L "$f" ]; then printf '%s -> %s\n' "$(basename "$f")" "$(readlink "$f" | sed "s|^$HOME|~|; s|^/var$HOME|~|")"; else basename "$f"; fi
  done
  end
} > "$OUT"

echo "Wrote $OUT"
