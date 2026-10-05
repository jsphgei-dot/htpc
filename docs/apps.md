# Apps

Everything here is added to Steam as a non Steam game, so it shows up in Big Picture and launches with the controller. The live list is in [`linux/inventory-snapshot.md`](../linux/inventory-snapshot.md).

## Video

| App | What it is | How it's wired |
|---|---|---|
| **YouTube TV kiosk** | `youtube.com/tv` in kiosk mode Brave, forced max quality, SponsorBlock, ad skipping | `~/.local/bin/youtube-tv-kiosk.sh`, a symlink into its own repo, [`youtube-tv-kiosk`](https://github.com/jsphgei-dot/youtube-tv-kiosk). Steam Input set to "Forced Off"; AntiMicroX handles the controller (see [Input](input.md)) |
| **DeckTube** | An off the shelf alternative YouTube TV client | AppImage in `~/Applications/` |
| **Switchfin** | Jellyfin client built for controllers | Flatpak `fun.dragonfly.switchfin` |
| **Kodi** | Media center | Flatpak `tv.kodi.Kodi` |
| jellyfin-mpv-shim | Cast from Jellyfin to mpv on this machine | `~/.local/bin/jellyfin-mpv-shim` (not a Steam shortcut) |

## Games

| App | How it's wired |
|---|---|
| **Steam library** | Native |
| **EmulationStation DE** | Frontend for the EmuDeck emulators. Its launcher lives on the external drive "Ballin" (below). Custom rules in `~/ES-DE/custom_systems/` launch RetroArch through [`retroarch-xcb-wrapper.sh`](../linux/bin/retroarch-xcb-wrapper.sh), so ES-DE waits for the game instead of returning immediately |
| **Minecraft Bedrock Launcher** | Flatpak `io.mrarm.mcpelauncher` |
| Emulators | Through EmuDeck: AppImages in `~/Applications/` (Cemu, DuckStation, PCSX2, RPCS3, shadPS4, Azahar, Vita3K) plus Flatpaks (RetroArch, Dolphin, PPSSPP, melonDS, PrimeHack, xemu, ScummVM, Supermodel) |
| **Decky Loader** + EmuDecky | Plugin loader inside Big Picture's Quick Access menu (`plugin_loader.service`). EmuDecky shows EmuDeck controls and hotkeys there |

## The "Ballin" external drive

EmuDeck's ROMs, saves and the ES-DE launcher live on a USB drive labelled **Ballin**. It mounts at `/run/media/system/Ballin`, but EmuDeck and the Steam shortcut expect `/run/media/redacted/Ballin`.

`ballin-symlink.path` watches for the mount and runs `ballin-symlink.service`, which links one path to the other. Both are in [`linux/systemd-system/`](../linux/systemd-system/), installed in `/etc/systemd/system/`. Without the drive, EmulationStation DE won't launch; everything else works.
