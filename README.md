# htpc

The software stack that turns a portable laptop into a couch gaming and media machine you run entirely from a controller: power it on (or wake it with the wired controller's Home button), land in Steam Big Picture, and launch YouTube, Jellyfin, Minecraft or emulated games without touching a keyboard or mouse.

It runs on **Bazzite Linux** today, the suite also installs on plain Fedora (KDE) and Linux Mint 22 (Cinnamon), and there's a [Windows version](docs/windows.md) of the stack.

**What's coming:** the [roadmap](ROADMAP.md) shows what's being worked on now, what's next and what's planned for later, plus recently shipped features. It's kept up to date as development goes on.

**Installing it:** download `htpc-suite-setup.run` (built with `linux/build-installer.sh`), make it executable and open it. It installs the HTPC Suite tray app and opens its window, where each part is one tick box; parts that need details (like the shared ROM folder's login) ask for them in a small form. Everything starts off, so nothing changes until you tick it. From a checkout, `linux/install.sh` does the same.

**Hardware, briefly:** an Acer Aspire 5 A515-44-R2SA laptop (Ryzen 7 4700U, Radeon Vega graphics with no AV1 hardware decode) connected over HDMI, with a wired PowerA Xbox Series X controller as the main controller. It's a laptop, not a dedicated HTPC. It moves between setups, so the display varies. See [Displays](docs/boot-to-couch.md#displays).

## Requirements

**Linux**
* Bazzite (the main target), plain Fedora with KDE Plasma, or Linux Mint 22 with Cinnamon, plus Flatpak with Flathub. Steam comes with Bazzite, and the suite's Programs list installs it on Fedora (from RPM Fusion) and Mint
* Python 3.11 or newer. PySide6 is used if it's there, otherwise the installer puts it in its own environment
* `sudo` for the one time system setup. On plain Fedora and Mint the installer adds what Bazzite already ships (cifs-utils, python3-evdev, xdotool, jq, FUSE, and on Mint the Python environment tools and the X libraries Qt needs) with `dnf` or `apt`
* A git clone of this repo, so the tray app can tell when the suite has an update (the single file installer can't)
* Autologin works with Plasma's login screen, SDDM and LightDM. Support for GNOME's GDM is new and untested. L3 + R3 quit closes windows through KWin on KDE and with an Alt+F4 key press on Cinnamon. Emulator window rules and the phone bottom screen's virtual screen are KDE Plasma only
* Only for the parts that use them: EmuDeck (its launchers, which save sync, the couch fixes, the phone bottom screen and the Steam game shortcuts build on) and Decky Loader (Panel in Steam), both under Programs in the suite, distrobox (phone bottom screen, which makes its own `vnc-box`), and `gh` logged in (YouTube TV kiosk release, since that repo is private). Switching on the YouTube TV kiosk installs Brave and AntiMicroX

**Windows**
* Windows 10 or 11 with winget and Windows PowerShell 5.1
* Python 3.11 or newer, which the installer gets with winget if it's missing
* Developer Mode, for the shared ROM folder and ROM library links. The suite can switch it on under System
* git, for suite update notifications

**Shared ROM folder and save sync**
* A PC that shares its game folder over SMB with a login, reachable by name, Tailscale or address. Save sync also needs to write to it

## The stack

```
 Controller (Xbox / 8BitDo)  ·  phone: KDE Connect + HeliBoard
            │
 ┌──────────▼───────────────────────────────────────────────┐
 │ Steam Big Picture  (autostarts at login)                 │
 │   Steam Input  ·  Decky Loader (EmuDecky)                │
 │   Shortcuts: YouTube TV kiosk · Switchfin ·              │
 │              Prism Launcher (Minecraft) ·                │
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
| [Roadmap](ROADMAP.md) | What's being worked on now, next and later, what each feature adds or replaces, and what shipped recently |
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
| Emulation | [EmuDeck](https://github.com/dragoonDorise/EmuDeck), [RetroArch](https://github.com/libretro/RetroArch), [Dolphin](https://github.com/dolphin-emu/dolphin), [melonDS](https://github.com/melonDS-emu/melonDS), [Azahar](https://github.com/azahar-emu/azahar), [PCSX2](https://github.com/PCSX2/pcsx2), [Cemu](https://github.com/cemu-project/Cemu), [SteamGridDB](https://www.steamgriddb.com) (art) |
| Video | [Switchfin](https://github.com/dragonflylee/switchfin), [Jellyfin MPV Shim](https://github.com/jellyfin/jellyfin-mpv-shim) |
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

## License

The suite is free software under the [GNU General Public License version 3](LICENSE). `shared/suite/mfusepy.py` is a copy of [mfusepy](https://github.com/mxmlnkn/mfusepy) and keeps its own ISC license in the file header. Every program the suite installs, like Steam, the emulators, Brave and AntiMicroX, comes from its own publisher under its own license and is not part of this repo.

## Legal notices

* **No games, BIOS or firmware are included.** The suite only links and launches files you already have. Use only games, BIOS and firmware files you own and have the right to use where you live.
* **Not affiliated.** This project is not made by, affiliated with or endorsed by Valve, Microsoft, Nintendo, Sony, Google, YouTube, Mojang or any emulator project. Their names and trademarks belong to their owners and appear here only to say what the suite works with.
* **YouTube TV kiosk.** The kiosk is an unofficial way to watch `youtube.com/tv` that blocks ads and skips sponsor segments. You are responsible for following YouTube's Terms of Service where you use it.
* **No warranty.** The suite changes system settings and runs some steps as root. It comes with no warranty, as the license explains. Read what a part does before you turn it on.

## AI assistance

This code was made with AI assistance and reviewed by its author.
