#!/usr/bin/env bash
# Live check for the laptop panel staying on after a game (needs the TV connected and the phone screen part on). Runs the installed EmuDeck couch hook as if it were the
# melonDS launcher (no emulator starts), lets the bottom screen set up, then ends the launcher's process group
# with SIGTERM twice, the second one while the cleanup runs, like Steam ending the launcher early.
# With "kill" as the second argument it ends the group with SIGKILL instead, like Steam force closing a game whose
# emulator was slow to close, so only the guard unit outside the group can put the screens back.
# Save sync is skipped with SAVE_SYNC_HOOKED so no sync runs.
out=${1:?log file}
mode=${2:-term}
panel() { cat /sys/class/drm/card1-eDP-1/enabled; }
: > "$out"
echo "before: panel $(panel)" >> "$out"
SAVE_SYNC_HOOKED=1 setsid bash -c '. "$HOME/.config/EmuDeck/htpc-couch.sh"; sleep 600 & wait $!' melonds.sh &
pid=$!
sleep 6
echo "after prep: panel $(panel), phone share $(systemctl --user is-active ds-phone-screen.service), lowered flag $([ -f ~/.config/ds-bottom-screen/panel-lowered ] && echo yes || echo no)" >> "$out"
echo "guard: $(systemctl --user is-active ds-bottom-screen-guard.service)" >> "$out"
if [ "$mode" = kill ]; then
    kill -KILL -- "-$pid"
else
    kill -TERM -- "-$pid"
    sleep 0.5
    kill -TERM -- "-$pid" 2>/dev/null
fi
for i in $(seq 40); do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
# The guard checks once a second and the screens take a few seconds to change
sleep 6
echo "launcher gone: $(kill -0 "$pid" 2>/dev/null && echo no || echo yes)" >> "$out"
echo "after end: panel $(panel), phone share $(systemctl --user is-active ds-phone-screen.service), lowered flag $([ -f ~/.config/ds-bottom-screen/panel-lowered ] && echo yes || echo no)" >> "$out"
echo "guard after end: $(systemctl --user is-active ds-bottom-screen-guard.service)" >> "$out"
