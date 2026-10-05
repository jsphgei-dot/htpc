#!/bin/bash
# flatpak run exits early once it hands off to the sandboxed process, which
# breaks ES-DE's wait() on this script (the real retroarch process gets
# reparented to Steam's reaper instead, and ES-DE thinks the game already
# closed). Stay alive until the actual retroarch process is gone so ES-DE
# correctly keeps waiting for it.
/home/user/.local/share/flatpak/exports/bin/org.libretro.RetroArch "$@" >> /home/user/retroarch-wrapper-debug.log 2>&1
while pgrep -x retroarch > /dev/null; do
    sleep 1
done
