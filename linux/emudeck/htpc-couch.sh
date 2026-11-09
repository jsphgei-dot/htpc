# Sourced at the end of the EmuDeck settings.sh by the htpc suite for every EmuDeck launcher

# Keeps EmuDeck automap off for Dolphin
autoMapDolphin=false

# Runs emulator windows through XWayland with the Steam virtual pad shown as a generic pad
export QT_QPA_PLATFORM=xcb
export SDL_VIDEODRIVER=x11
export GDK_BACKEND=x11
unset SteamVirtualGamepadInfo

# Undoes what the hooks below set up once the launcher exits
# Steam ending the launcher must not cut this short, or the laptop panel stays on
htpc_couch_exit() {
    trap '' TERM HUP INT
    if [ -n "${htpc_ds_restore:-}" ]; then "$HOME/.local/bin/ds-bottom-screen" restore; fi
    if [ -n "${htpc_save_sync:-}" ]; then setsid -f "$HOME/.local/bin/htpc-save-sync" after-game >/dev/null 2>&1; fi
}

# Splits the DS 3DS and Wii U bottom screen to the phone from the top level launcher only
if [ "${BASH_SUBSHELL:-0}" = 0 ] && [ -z "${DS_BOTTOM_HOOKED:-}" ] && [ -x "$HOME/.local/bin/ds-bottom-screen" ]; then
case "$(basename "$0") $*" in
    melonds.sh*|azahar.sh*|cemu.sh*|*net.kuribo64.melonDS*|*org.azahar_emu.Azahar*|*info.cemu.Cemu*)
        export DS_BOTTOM_HOOKED=1
        "$HOME/.local/bin/ds-bottom-screen" prep
        htpc_ds_restore=1
        trap htpc_couch_exit EXIT
        trap 'exit 143' TERM HUP INT
        ;;
esac
fi

# Syncs saves before the game and after it from the top level launcher only
# The sync before waits for the share at most half a minute, and the one after runs on its own so Steam is not held up
if [ "${BASH_SUBSHELL:-0}" = 0 ] && [ -z "${SAVE_SYNC_HOOKED:-}" ] && [ -x "$HOME/.local/bin/htpc-save-sync" ] \
    && [ -e "$HOME/.local/share/htpc-suite/save-sync-on" ]; then
    export SAVE_SYNC_HOOKED=1
    "$HOME/.local/bin/htpc-save-sync" before-game "$$" >/dev/null 2>&1
    htpc_save_sync=1
    trap htpc_couch_exit EXIT
    trap 'exit 143' TERM HUP INT
fi
