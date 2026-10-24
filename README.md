# htpc

The software stack that turns a portable laptop into a couch gaming and media machine you run entirely from a controller: power it on (or wake it with the wired controller's Home button), land in Steam Big Picture, and launch YouTube, Jellyfin, Kodi or emulators without touching a keyboard or mouse.

It runs on **Bazzite Linux** today, and there's a [Windows version](docs/windows.md) of the stack.

**Installing it:** download `htpc-suite-setup.run` (built with `linux/build-installer.sh`), make it executable and open it. It installs the HTPC Suite tray app and opens its window, where each part is one tick box; parts that need details (like the shared ROM folder's login) ask for them in a small form. Everything starts off, so nothing changes until you tick it. From a checkout, `linux/install.sh` does the same.

**Hardware, briefly:** an Acer Aspire 5 A515-44-R2SA laptop (Ryzen 7 4700U, Radeon Vega graphics with no AV1 hardware decode) connected over HDMI, with a wired PowerA Xbox Series X controller as the main controller. It's a laptop, not a dedicated HTPC. It moves between setups, so the display varies. See [Displays](docs/boot-to-couch.md#displays).

## The stack

```
 Controller (Xbox / 8BitDo)  ·  phone: KDE Connect + HeliBoard
            │
 ┌──────────▼───────────────────────────────────────────────┐
 │ Steam Big Picture  (autostarts at login)                 │
 │   Steam Input  ·  Decky Loader (EmuDecky)                │
 │   Shortcuts: YouTube TV kiosk · Switchfin · Kodi ·       │
 │              EmulationStation DE · Prism Launcher ·      │
 │              every game, with pinned titles and art      │
 ├──────────────────────────────────────────────────────────┤
 │ Emulators (Flatpak): RetroArch · Dolphin · melonDS ·     │
 │   Azahar · PCSX2 · Cemu, launched through EmuDeck        │
 │ Games: shared ROM folder from another PC, linked into    │
 │   ~/Emulation/roms                                       │
 ├──────────────────────────────────────────────────────────┤
 │ Helpers: AntiMicroX (kiosk input) · l3r3-quit ·          │
 │          phone bottom screen · usb-wake                  │
 ├──────────────────────────────────────────────────────────┤
 │ KDE Plasma 6 on Wayland  (autologin)                     │
 ├──────────────────────────────────────────────────────────┤
 │ Bazzite (Fedora Atomic image, no layered packages)       │
 └──────────────────────────────────────────────────────────┘
   Remote management: Tailscale · SSH · KDE remote desktop
```

## Docs

| Doc | Covers |
|---|---|
| [Boot to couch](docs/boot-to-couch.md) | OS, autologin, Big Picture on startup, wake from suspend, displays, audio, updates |
| [Apps](docs/apps.md) | Everything launchable from Big Picture, and how each is wired in |
| [Input](docs/input.md) | Controllers, Steam Input vs AntiMicroX, the L3 + R3 quit helper, phone as remote and as the DS bottom screen |
| [Shared ROM folder](docs/shared-roms.md) | Mounting the games share and linking it into the EmuDeck roms folders |
| [Steam game shortcuts](docs/steam-games.md) | Every game in Steam with pinned titles and art, and how to fix a wrong one |
| [Remote access](docs/remote-access.md) | Managing the machine without sitting at it |
| [Known issues and lessons](docs/known-issues.md) | Gotchas found the hard way, and open problems |
| [Windows](docs/windows.md) | The same stack on Windows: the suite installer, the L3 + R3 helper, autologin, wake, apps |

## Repos

**This project:**

| Repo | What it is |
|---|---|
| [`htpc`](https://github.com/jsphgei-dot/htpc) (this repo) | The stack: docs, configs, the L3 + R3 helpers |
| [`youtube-tv-kiosk`](https://github.com/jsphgei-dot/youtube-tv-kiosk) | The YouTube TV kiosk for Linux and Windows |

**Upstream projects the stack is built on:**

| Layer | Project |
|---|---|
| OS | [Bazzite](https://github.com/ublue-os/bazzite) |
| Big Picture add ons | [Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader), [EmuDecky](https://github.com/EmuDeck/EmuDecky) |
| Games | [Prism Launcher](https://github.com/PrismLauncher/PrismLauncher) (Minecraft) |
| Emulation | [EmuDeck](https://github.com/dragoonDorise/EmuDeck), [ES-DE](https://gitlab.com/es-de/emulationstation-de) (GitLab), [RetroArch](https://github.com/libretro/RetroArch), [Dolphin](https://github.com/dolphin-emu/dolphin), [melonDS](https://github.com/melonDS-emu/melonDS), [Azahar](https://github.com/azahar-emu/azahar), [PCSX2](https://github.com/PCSX2/pcsx2), [Cemu](https://github.com/cemu-project/Cemu), [Steam ROM Manager](https://github.com/SteamGridDB/steam-rom-manager), [SteamGridDB](https://www.steamgriddb.com) (art) |
| Video | [Switchfin](https://github.com/dragonflylee/switchfin), [Kodi](https://github.com/xbmc/xbmc), [Jellyfin MPV Shim](https://github.com/jellyfin/jellyfin-mpv-shim) |
| Kiosk browser and blocking | [Brave](https://github.com/brave/brave-browser), [uBlock Origin](https://github.com/gorhill/uBlock), [SponsorBlock](https://github.com/ajayyy/SponsorBlock) |
| Controller input | [AntiMicroX](https://github.com/AntiMicroX/antimicrox), [python-evdev](https://github.com/gvalkov/python-evdev) (used by the Linux L3 + R3 helper) |
| Phone as remote | [KDE Connect](https://invent.kde.org/network/kdeconnect-kde) (KDE GitLab), [HeliBoard](https://github.com/HeliBorg/HeliBoard) |
| Remote access | [Tailscale](https://github.com/tailscale/tailscale) |

## Repo layout

Same structure as the kiosk repo: one folder per platform, plus what both share.

* `linux/`: copies of every hand made config on the Bazzite machine, with an [index](linux/README.md) of where each installs. `linux/install.sh` installs the HTPC Suite tray app and can install or remove every part from the command line, all opt in (`--list`, `--enable`, `--disable`, `--all`, `--uninstall`). `linux/inventory.sh` regenerates [`linux/inventory-snapshot.md`](linux/inventory-snapshot.md) from the live system (names and versions only, nothing identifying). Run it after changing the setup and commit the result.
* `windows/`: `windows/install.ps1`, the same suite for Windows with the same options, plus the Windows L3 + R3 helper (source, build script, tests) and the controller wake script. See [Windows](docs/windows.md).
* `shared/`: files that work on both, like the suite itself (`shared/suite/`: the tray app, the part definitions, the ROM link builder, the Steam shortcut manager and their editable rules), Steam Input layouts, AntiMicroX profiles, and the HeliBoard D-pad layout for the phone.
* `docs/`: the stack, with Linux and Windows differences called out.
* The YouTube TV kiosk has its own repo, [`youtube-tv-kiosk`](https://github.com/jsphgei-dot/youtube-tv-kiosk). `linux/install.sh` installs it as one of the suite's scripts.

---

<sub>this code was made using ai assistance</sub>
