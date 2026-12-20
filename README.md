# htpc

The software stack that turns a portable laptop into a couch gaming and media machine you run entirely from a controller: power it on (or wake it with the wired controller's Home button), land in Steam Big Picture, and launch Jellyfin, Minecraft or emulated games without touching a keyboard or mouse.

It runs on **Bazzite Linux** today, the suite also installs on plain Fedora (KDE) and Linux Mint 22 (Cinnamon), and there's a [Windows version](docs/windows.md) of the stack.

**What's coming:** the [roadmap](ROADMAP.md) shows what's being worked on now, what's next and what's planned for later, plus recently shipped features. It's kept up to date as development goes on.

**Community:** join the [HTPC Forum Discord](https://discord.gg/YXcTSfVxvC) to ask questions and show your setup. Report bugs as [GitHub issues](https://github.com/jsphgei-dot/htpc/issues) so they don't get lost.

**Setup guide:** the [HTPC Suite setup guide](https://jsphgei-dot.github.io/htpc/) asks how your PCs are set up and walks you through sharing your games, installing the suite on each PC and pairing your phone, step by step.

**Installing it:** download `htpc-suite-setup.run` (built with `linux/build-installer.sh`), make it executable and open it. It installs the HTPC Suite tray app and opens its window, where each part is one tick box; parts that need details (like the shared ROM folder's login) ask for them in a small form. Everything starts off, so nothing changes until you tick it. From a checkout, `linux/install.sh` does the same. On Windows, download [`windows/setup.ps1`](windows/setup.ps1) and run it from a normal PowerShell with `powershell -ExecutionPolicy Bypass -File setup.ps1`.

**Hardware, briefly:** an Acer Aspire 5 A515-44-R2SA laptop (Ryzen 7 4700U, Radeon Vega graphics with no AV1 hardware decode) connected over HDMI, with a wired PowerA Xbox Series X controller as the main controller. It's a laptop, not a dedicated HTPC. It moves between setups, so the display varies. See [Displays](docs/boot-to-couch.md#displays).

## Requirements

**Linux**
* Bazzite (the main target), plain Fedora with KDE Plasma, or Linux Mint 22 with Cinnamon, plus Flatpak with Flathub. Steam comes with Bazzite, and the suite's Programs list installs it on Fedora (from RPM Fusion) and Mint
* Python 3.11 or newer to run the installer. On Linux (x86_64) the suite then runs on its own Python 3.14 with PySide6 and evdev, which the installer downloads (about 120 MB, 365 MB installed) so an OS update can't break the tray app. Where that download fails, it uses the system Python and a PySide6 environment as before
* `sudo` for the one time system setup. On plain Fedora and Mint the installer adds what Bazzite already ships (cifs-utils, python3-evdev, xdotool, jq, FUSE, and on Mint the Python environment tools and the X libraries Qt needs) with `dnf` or `apt`
* git, which Bazzite, Fedora and Mint already have. The installer keeps the suite's own copy of this repo in `~/.local/share/htpc-suite/source` and updates from it, so no GitHub account is needed
* Automatic sign in works with the Plasma sign in screen, SDDM and LightDM. Support for GNOME's GDM is new and untested. L3 + R3 close closes windows through KWin on KDE and with an Alt+F4 key press on Cinnamon. Emulator window rules and the phone bottom screen's virtual screen are KDE Plasma only
* Only for the parts that use them: EmuDeck (its launchers, which save sync, the couch fixes, the phone bottom screen and the Steam game shortcuts build on) and Decky Loader (Panel in Steam), both under Programs in the suite

**Windows**
* Windows 10 or 11 with winget and Windows PowerShell 5.1
* Python 3.11 or newer, which the installer gets with winget if it's missing
* Developer Mode, for the shared ROM folder and ROM library links. The suite can switch it on under System
* Git for updates, or none: `setup.ps1` then downloads MinGit into the suite's own folder

**Shared ROM folder and save sync**
* A PC that shares its game folder over SMB with a login, reachable by name, Tailscale or address. Save sync also needs to write to it

## The stack

How the reference laptop is set up. Not all of it comes from HTPC Suite. See [which projects the suite ships](#repos).

```
 Controller (Xbox / 8BitDo)  ·  phone: KDE Connect + HeliBoard
            │
 ┌──────────▼───────────────────────────────────────────────┐
 │ Steam Big Picture  (autostarts at login)                 │
 │   Steam Input  ·  Decky Loader (EmuDecky)                │
 │   Shortcuts: Switchfin · Prism Launcher (Minecraft) ·    │
 │              every game, with pinned titles and art      │
 ├──────────────────────────────────────────────────────────┤
 │ Emulators (Flatpak): RetroArch · Dolphin · melonDS ·     │
 │   Azahar · PCSX2 · Cemu, launched through EmuDeck        │
 │ Games: shared ROM folder from another PC, linked into    │
 │   ~/Emulation/roms                                       │
 ├──────────────────────────────────────────────────────────┤
 │ Helpers: l3r3-quit · phone bottom screen · usb-wake      │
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
| [Changelog](shared/suite/CHANGELOG.md) | What changed in the suite, newest first. Also in the app under **What's new** |
| [Roadmap](ROADMAP.md) | What's being worked on now, next and later, what each feature adds or replaces, and what shipped recently |
| [Boot to couch](docs/boot-to-couch.md) | OS, autologin, Big Picture on startup, wake from suspend, displays, audio, updates |
| [Apps](docs/apps.md) | Everything launchable from Big Picture, and how each is wired in |
| [Input](docs/input.md) | Controllers, Steam Input, the L3 + R3 close helper, phone as remote and as the DS bottom screen |
| [Shared ROM folder](docs/shared-roms.md) | Mounting the games share and linking it into the EmuDeck roms folders |
| [Steam game shortcuts](docs/steam-games.md) | Every game in Steam with pinned titles and art, and how to fix a wrong one |
| [Remote access](docs/remote-access.md) | Managing the machine without sitting at it |
| [Known issues and lessons](docs/known-issues.md) | Gotchas found the hard way, and open problems |
| [Windows](docs/windows.md) | The same stack on Windows: the suite installer, the L3 + R3 helper, autologin, wake, apps |

## Repos

**This project:**

| Repo | What it is |
|---|---|
| [`htpc`](https://github.com/jsphgei-dot/htpc) (this repo) | HTPC Suite (the tray app, its installer and every part), plus the docs and configs of the reference laptop |

**Our forks:** patched builds the suite installs in place of the upstream release. Each one follows its upstream project's releases, and the suite installs only builds signed with its own key.

| Repo | Upstream | What it changes | Used by |
|---|---|---|---|
| [`azahar-htpc`](https://github.com/jsphgei-dot/azahar-htpc) | [Azahar](https://github.com/azahar-emu/azahar) | The bottom screen on a second display, fixes for crashes on close, asynchronous shaders without texture glitches, and made up WiFi networks for games that look for them | Azahar, on Linux |
| [`sunshine-htpc`](https://github.com/jsphgei-dot/sunshine-htpc) | [Sunshine](https://github.com/LizardByte/Sunshine) | Streams one screen to the phone in portrait without the pointer, tells a paired phone how to join the PC's own WiFi network, and signed Linux AppImage and Windows builds | Phone bottom screen |
| [`moonlight-htpc`](https://github.com/jsphgei-dot/moonlight-htpc) | [Moonlight for Android](https://github.com/moonlight-stream/moonlight-android) | Installs beside the official Moonlight as Moonlight HTPC: streams upright when the PC's screen is portrait, pairs by QR code, joins the PC's WiFi network from the PC list, sends the phone's motion and updates itself | The phone that shows the bottom screen |

**Upstream projects, and which ones HTPC Suite ships:**

HTPC Suite installs only what a part you switch on needs, and nothing until you switch it on. Everything else in [the stack](#the-stack) above is how the reference laptop is set up, not something the suite installs.

*Installed by the suite* when you switch on the part named:

| Project | Part | Platform |
|---|---|---|
| [Steam](https://store.steampowered.com) | Steam | Linux (Fedora, Mint), Windows. Bazzite already has it |
| [Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader) | Decky Loader | Linux |
| [EmuDeck](https://github.com/dragoonDorise/EmuDeck) | EmuDeck (opens EmuDeck's own setup) | Linux |
| [RetroArch](https://github.com/libretro/RetroArch), [Dolphin](https://github.com/dolphin-emu/dolphin), [melonDS](https://github.com/melonDS-emu/melonDS), [PCSX2](https://github.com/PCSX2/pcsx2), [Cemu](https://github.com/cemu-project/Cemu) | One part each | Linux (Flatpak), Windows (winget, Dolphin's beta release) |
| [Azahar](https://github.com/azahar-emu/azahar) | Azahar | Linux (Flatpak, then a patched build), Windows (winget) |
| [Switchfin](https://github.com/dragonflylee/switchfin) | Switchfin | Linux, Windows |
| [evdevhook2](https://github.com/v1993/evdevhook2) | Motion controls | Linux |
| [Sunshine](https://github.com/LizardByte/Sunshine) (our patched fork, [sunshine-htpc](https://github.com/jsphgei-dot/sunshine-htpc)), krfb's virtual screen | Phone bottom screen | Linux |
| [ViGEmBus](https://github.com/nefarius/ViGEmBus) | Virtual test controller | Windows |
| [python-evdev](https://github.com/gvalkov/python-evdev) | The installer, for L3 + R3 close and controller input | Linux (Fedora, Mint). Bazzite already has it |
| [python-build-standalone](https://github.com/astral-sh/python-build-standalone), [PySide6](https://doc.qt.io/qtforpython-6/), [evdev-binary](https://pypi.org/project/evdev-binary/) | The suite's own Python, always installed | Linux (x86_64) |

*Used by the suite, but you set these up yourself:*

| Project | What for |
|---|---|
| Flatpak with [Flathub](https://flathub.org) | Where the Linux emulators and apps come from |
| [Moonlight](https://moonlight-stream.org) on the phone | Phone bottom screen |
| [Tailscale](https://github.com/tailscale/tailscale) | Optional. Reaching the shared ROM folder by device name from any network |
| [SteamGridDB](https://www.steamgriddb.com) | Art for Steam game shortcuts. Needs your own API key |

*On the reference laptop only, not shipped by the suite:*

| Project | What it does there |
|---|---|
| [Bazzite](https://github.com/ublue-os/bazzite) | The OS |
| [EmuDecky](https://github.com/EmuDeck/EmuDecky) | EmuDeck's Decky plugin |
| [Prism Launcher](https://github.com/PrismLauncher/PrismLauncher) | Minecraft |
| [Jellyfin MPV Shim](https://github.com/jellyfin/jellyfin-mpv-shim) | Casting video from Jellyfin |
| [KDE Connect](https://invent.kde.org/network/kdeconnect-kde) (KDE GitLab), [HeliBoard](https://github.com/HeliBorg/HeliBoard) | The phone as a remote and keyboard. The HeliBoard layout is in `shared/`, but nothing installs it |

## Repo layout

One folder per platform, plus what both share.

* `linux/`: copies of every hand made config on the Bazzite machine, with an [index](linux/README.md) of where each installs. `linux/install.sh` installs the HTPC Suite tray app and can install or remove every part from the command line, all opt in (`--list`, `--enable`, `--disable`, `--all`, `--uninstall`). `linux/inventory.sh` writes a snapshot of the live system (names and versions only, nothing identifying) for checking the docs against what's installed.
* `windows/`: `windows/install.ps1`, the same suite for Windows with the same options, plus the Windows L3 + R3 helper (source, build script, tests) and the controller wake script. See [Windows](docs/windows.md).
* `shared/`: files that work on both, like the suite itself (`shared/suite/`: the tray app, the part definitions, the ROM link builder, the Steam shortcut manager and their editable rules), Steam Input layouts, an AntiMicroX profile, and the HeliBoard D-pad layout for the phone.
* `docs/`: the stack, with Linux and Windows differences called out.

## License

The suite is free software under the [GNU General Public License version 3](LICENSE). `shared/suite/mfusepy.py` is a copy of [mfusepy](https://github.com/mxmlnkn/mfusepy) and keeps its own ISC license in the file header. Every program the suite installs, like Steam, and the emulators, comes from its own publisher under its own license and is not part of this repo.

## Legal notices

* **No games, BIOS or firmware are included.** The suite only links and launches files you already have. Use only games, BIOS and firmware files you own and have the right to use where you live.
* **Not affiliated.** This project is not made by, affiliated with or endorsed by Valve, Microsoft, Nintendo, Sony, Google, Mojang or any emulator project. Their names and trademarks belong to their owners and appear here only to say what the suite works with.
* **No warranty.** The suite changes system settings and runs some steps as root. It comes with no warranty, as the license explains. Read what a part does before you turn it on.

## AI assistance

This code was made with AI assistance and reviewed by its author.
