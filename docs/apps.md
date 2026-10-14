# Apps

Everything here is added to Steam as a non Steam game, so it shows up in Big Picture and launches with the controller. The live list is in [`linux/inventory-snapshot.md`](../linux/inventory-snapshot.md).

## Video

| App | What it is | How it's wired |
|---|---|---|
| **YouTube TV kiosk** | `youtube.com/tv` in kiosk mode Brave, forced max quality, SponsorBlock, ad skipping | `~/.local/bin/youtube-tv-kiosk.sh`, a symlink into its own repo, [`youtube-tv-kiosk`](https://github.com/jsphgei-dot/youtube-tv-kiosk). Steam Input set to "Forced Off"; AntiMicroX handles the controller (see [Input](input.md)) |
| **Switchfin** | Jellyfin client built for controllers | Flatpak `fun.dragonfly.switchfin` |
| **Kodi** | Media center | Flatpak `tv.kodi.Kodi` |
| jellyfin-mpv-shim | Cast from Jellyfin to mpv on this machine | `~/.local/bin/jellyfin-mpv-shim` (not a Steam shortcut) |

**Not recommended:** DeckTube (an off the shelf YouTube TV client) is still installed as a shortcut, but it doesn't work reliably on this laptop. The YouTube TV kiosk covers YouTube and is lighter, so use that instead.

## Games

| App | How it's wired |
|---|---|
| **Steam library** | Native |
| **Emulated games** | One Steam shortcut per game with pinned titles and art, from the suite's **Steam game shortcuts**. See [Steam game shortcuts](steam-games.md). The games come from another PC's shared folder. See [Shared ROM folder](shared-roms.md) |
| **EmulationStation DE** | Frontend for the EmuDeck emulators, launched from `~/Emulation/tools/launchers/es-de/es-de.sh`. Custom rules in `~/ES-DE/custom_systems/` launch RetroArch through [`retroarch-xcb-wrapper.sh`](../linux/bin/retroarch-xcb-wrapper.sh), so ES-DE waits for the game instead of returning immediately |
| **Prism Launcher** | Minecraft (Java edition), chosen for its dead simple mod loader setup. Flatpak `org.prismlauncher.PrismLauncher`. It can run from a Steam shortcut, so it launches from Big Picture like everything else. On Linux the shortcut needs a few compatibility fixes before Steam registers it properly |
| **Decky Loader** + EmuDecky | Plugin loader inside Big Picture's Quick Access menu (`plugin_loader.service`). EmuDecky shows EmuDeck controls and hotkeys there |

**Not recommended:** the Minecraft Bedrock Launcher shortcut (Flatpak `io.mrarm.mcpelauncher`) is still installed, but Prism Launcher is the Minecraft option to use.

## Emulators

The six emulators with games on the shared folder are installed by the suite as Flatpaks, each with the folder access it needs. EmuDeck still provides the launchers in `~/Emulation/tools/launchers` that the Steam shortcuts call.

| Systems | Emulator | Flatpak | Notes |
|---|---|---|---|
| NES, SNES, N64, Game Boy Advance | RetroArch (Mesen, Snes9x, Mupen64Plus Next, mGBA) | `org.libretro.RetroArch` | |
| GameCube, Wii | Dolphin | `org.DolphinEmu.dolphin-emu` | Pads mapped by hand to "Steam Virtual Gamepad", so EmuDeck's automap stays off |
| DS | melonDS | `net.kuribo64.melonDS` | Bottom screen can go to the phone. See [Input](input.md#phone-as-the-ds-3ds-and-gamepad-bottom-screen) |
| 3DS | Azahar | `org.azahar_emu.Azahar` | Shares `~/.config/azahar-emu` and `~/.local/share/azahar-emu` with the old AppImage, so installed titles and saves carry over |
| PS2 | PCSX2 | `net.pcsx2.PCSX2` | Keeps its own config inside the Flatpak (`--nofilesystem=xdg-config/PCSX2`), away from EmuDeck's defaults |
| Wii U | Cemu | `info.cemu.Cemu` | Shares `~/.config/Cemu` with the old AppImage |

**Why Flatpaks and not EmuDeck's AppImages.** The AppImages don't update on their own (Azahar kept nagging with update popups), and EmuDeck rewrites their configs with its defaults, which brought back screen flicker and the wrong stretch after it was fixed. Flatpaks update with `flatpak update` and Bazzite's automatic updates. EmuDeck's launchers start an AppImage whenever one is in `~/Applications`, so the suite's **Emulator settings** moves those AppImages aside (as `.htpc-suite.bak`) and puts them back when switched off.

**Emulator settings** also places the tuned configs captured from the laptop (copies in [`linux/emulators/`](../linux/emulators/)): controller bindings, display and path settings, update checks off, and no recent file lists. They're placed once and never overwritten by an update, so changes made inside an emulator stick.

**EmuDeck couch fixes** hooks [`linux/emudeck/htpc-couch.sh`](../linux/emudeck/htpc-couch.sh) onto the end of EmuDeck's `settings.sh`, which every EmuDeck launcher loads. It runs emulator windows through XWayland so Steam keeps the game's controller layout instead of dropping to the desktop layout, presents Steam's virtual pad generically so one binding works for any controller, and starts the phone bottom screen for DS, 3DS and Wii U games.

## The "Ballin" external drive

EmuDeck used to live on a USB drive labelled **Ballin**, which mounts at `/run/media/system/Ballin` while EmuDeck expected `/run/media/redacted/Ballin`. Everything has since moved to internal storage at `~/Emulation`, with the games on the shared folder.

The suite's **Emulation drive link** (`ballin-symlink.path` and `ballin-symlink.service` in [`linux/systemd-system/`](../linux/systemd-system/)) is still there for anyone running EmuDeck from that drive: it watches for the mount and links one path to the other.
