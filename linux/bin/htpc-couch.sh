# Sourced by htpc-emu for every emulator a Steam shortcut starts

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
    # Steam's launcher adopts anything started here, so a sync left running kept the game playing for minutes after it
    # closed. The tray takes it instead (in a moment), or it runs as its own user unit outside the game
    if [ -n "${htpc_save_sync:-}" ]; then "$HOME/.local/bin/htpc-save-sync" hand-off "${htpc_save_sets:-}" >/dev/null 2>&1; fi
}

# The saves of the emulator this launcher starts, so the sync after the game only checks those
case "$(basename "$0") $*" in
    melonds.sh*|*net.kuribo64.melonDS*) htpc_save_sets=melonds ;;
    azahar.sh*|*org.azahar_emu.Azahar*) htpc_save_sets=azahar ;;
    cemu.sh*|*info.cemu.Cemu*) htpc_save_sets=cemu ;;
    dolphin*.sh*|*org.DolphinEmu.dolphin-emu*) htpc_save_sets=dolphin-gc,dolphin-wii ;;
    pcsx2*.sh*|*net.pcsx2.PCSX2*) htpc_save_sets=pcsx2 ;;
    retroarch.sh*|*org.libretro.RetroArch*) htpc_save_sets=retroarch ;;
esac

# The game is the last argument in the Emulation folder, so save sync can check only that game's saves
htpc_game=""
for htpc_arg in "$@"; do
    case "$htpc_arg" in "$HOME"/Emulation/*) htpc_game=$htpc_arg ;; esac
done
unset htpc_arg

# Splits the DS 3DS and Wii U bottom screen to the phone from the top level launcher only
if [ "${BASH_SUBSHELL:-0}" = 0 ] && [ -z "${DS_BOTTOM_HOOKED:-}" ] && [ -x "$HOME/.local/bin/ds-bottom-screen" ]; then
case "$(basename "$0") $*" in
    melonds.sh*|azahar.sh*|cemu.sh*|*net.kuribo64.melonDS*|*org.azahar_emu.Azahar*|*info.cemu.Cemu*)
        export DS_BOTTOM_HOOKED=1
        # The launcher's arguments end with the ROM, which picks the game's phone screen choice
        "$HOME/.local/bin/ds-bottom-screen" prep "$$" "$(basename "$0")" "$@"
        htpc_ds_restore=1
        trap htpc_couch_exit EXIT
        trap 'exit 143' TERM HUP INT
        ;;
esac
fi

# Syncs saves before the game and after it from the top level launcher only
# Both only check the saves of this launcher's emulator. The sync before stops in time for the game to start, and the one
# after goes to the tray so Steam can end the session
if [ "${BASH_SUBSHELL:-0}" = 0 ] && [ -z "${SAVE_SYNC_HOOKED:-}" ] && [ -x "$HOME/.local/bin/htpc-save-sync" ] \
    && [ -e "$HOME/.local/share/htpc-suite/save-sync-on" ]; then
    export SAVE_SYNC_HOOKED=1
    "$HOME/.local/bin/htpc-save-sync" before-game "$$" "${htpc_save_sets:-}" "$htpc_game" >/dev/null 2>&1
    # The game's saves aren't on this PC yet, and a message says so
    [ $? = 75 ] && exit 1
    htpc_save_sync=1
    trap htpc_couch_exit EXIT
    trap 'exit 143' TERM HUP INT
fi
