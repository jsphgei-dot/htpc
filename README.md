# HTPC Suite

Turn a PC into a couch gaming and media machine you run entirely from a controller: power it on (or wake it with a wired controller's Home button), land in Steam Big Picture, and launch emulated games and media apps without touching a keyboard or mouse. It runs on Bazzite, plain Fedora (KDE) and Linux Mint 22 (Cinnamon), and on [Windows](docs/windows.md).

[![Tests](https://github.com/jsphgei-dot/htpc-suite/actions/workflows/tests.yml/badge.svg?branch=nightly)](https://github.com/jsphgei-dot/htpc-suite/actions/workflows/tests.yml)
[![Stable release](https://img.shields.io/github/v/tag/jsphgei-dot/htpc-suite?filter=v*&sort=semver&label=stable)](https://github.com/jsphgei-dot/htpc-suite/tags)
[![License: GPL v3](https://img.shields.io/github/license/jsphgei-dot/htpc-suite)](LICENSE)
[![Discord](https://img.shields.io/badge/Discord-HTPC%20Forum-5865F2?logo=discord&logoColor=white)](https://discord.gg/YXcTSfVxvC)

<p>
<img src="site/images/suite-games.png" alt="The HTPC Suite window, with parts that are ready to turn on tinted green" height="250"> <img src="site/images/big-picture.jpg" alt="A game added by the suite in Steam Big Picture, with its own title and art" height="250">
</p>

## Features

* **One window of opt in parts.** Each part is one switch, everything starts off, and turning a part off or uninstalling puts the PC back the way it was.
* **Your games from one shared folder.** Every PC reads the games from another PC's share, links them into the folders the emulators expect, and can keep chosen games on the PC to play away from home.
* **A Steam shortcut for every game,** with pinned titles and art and a collection for each console.
* **Six emulators, set up for the couch:** RetroArch, Dolphin, melonDS, Azahar, PCSX2 and Cemu, installed and tuned so the controller works through Steam Input.
* **Save sync** through the share, so a game carries on from any PC.
* **L3 + R3 closes any app,** including popups that a controller can't otherwise dismiss.
* **The phone as the DS and 3DS bottom screen or the Wii U GamePad,** with touch, motion, camera and microphone, over the PC's own WiFi network.
* **Boot to the couch:** automatic sign in, Big Picture at start, wake from a controller, and a power state for gaming, watching and idle.
* **Controller friendly settings and updates,** from HTPC Settings and a panel in Big Picture, on a Stable or Nightly channel.

[FEATURESET.md](FEATURESET.md) lists every part and tool.

## Getting started

The [setup guide](https://jsphgei-dot.github.io/htpc-suite/) asks how your PCs are set up and walks you through sharing your games, installing the suite on each PC and pairing your phone, step by step.

* **Windows:** download [`htpc-suite-setup.exe`](https://github.com/jsphgei-dot/htpc-suite/releases/download/nightly-build/htpc-suite-setup.exe) and open it. It needs no administrator rights, and HTPC Suite then shows in Settings under Apps, where it uninstalls. [`setup.ps1`](https://jsphgei-dot.github.io/htpc-suite/setup.ps1), run from a normal PowerShell with `powershell -ExecutionPolicy Bypass -File setup.ps1`, does the same without the Apps entry.
* **Fedora and Linux Mint:** add the HTPC Suite repository with the two commands on the guide's [Fedora](https://jsphgei-dot.github.io/htpc-suite/install-fedora.html) or [Linux Mint](https://jsphgei-dot.github.io/htpc-suite/install-mint.html) page, then `sudo dnf install htpc-suite` or `sudo apt install htpc-suite`, and open **HTPC Suite setup** from the app menu. Updates then come through the package manager.
* **Bazzite and other Linux:** download [`htpc-suite-setup.run`](https://jsphgei-dot.github.io/htpc-suite/htpc-suite-setup.run), make it executable and open it. From a checkout, `linux/install.sh` does the same.

Each installs the HTPC Suite tray app for your user and opens its window.

Parts that need details, like the shared folder's login, ask for them in a small form. Nothing changes until you turn a part on.

## Requirements

**Linux**
* Bazzite (the main target), plain Fedora with KDE Plasma, or Linux Mint 22 with Cinnamon, plus Flatpak with Flathub. Steam comes with Bazzite, and the suite's Programs list installs it on Fedora (from RPM Fusion) and Mint
* Python 3.11 or newer to run the installer. On Linux (x86_64) the suite then runs on its own Python 3.14 with PySide6 and evdev, which the installer downloads (about 120 MB, 365 MB installed) so an OS update can't break the tray app. Where that download fails, it uses the system Python and a PySide6 environment as before
* `sudo` for the one time system setup. On plain Fedora and Mint the installer adds what Bazzite already ships (cifs-utils, python3-evdev, xdotool, jq, FUSE, and on Mint the Python environment tools and the X libraries Qt needs) with `dnf` or `apt`
* git, which Bazzite, Fedora and Mint already have. The installer keeps the suite's own copy of this repo in `~/.local/share/htpc-suite/source` and updates from it, so no GitHub account is needed
* Automatic sign in works with the Plasma sign in screen, SDDM and LightDM. Support for GNOME's GDM is new and untested. L3 + R3 close closes windows through KWin on KDE and with an Alt+F4 key press on Cinnamon. Emulator window rules and the phone bottom screen's virtual screen are KDE Plasma only
* Only for the parts that use them: EmuDeck (its launchers, which save sync, the couch fixes, the phone bottom screen and the Steam game shortcuts build on) under Programs in the suite

**Windows**
* Windows 10 or 11 with winget and Windows PowerShell 5.1
* The OpenSSH Client, which Windows has by default, to check the suite's signed download
* Developer Mode, for the shared ROM folder and ROM library links. The suite can switch it on under System

**Shared ROM folder and save sync**
* A PC that shares its game folder over SMB with a login, reachable by name, Tailscale or address. Save sync also needs to write to it

## Docs

| Doc | Covers |
|---|---|
| [Changelog](shared/suite/CHANGELOG.md) | What changed in the suite, newest first. Also in the app under **What's new** |
| [Roadmap](ROADMAP.md) | What's being worked on now, next and later, what each feature adds or replaces, and what shipped recently |
| [Boot to couch](docs/boot-to-couch.md) | OS, autologin, Big Picture on startup, wake from suspend, power state |
| [Apps](docs/apps.md) | Everything launchable from Big Picture, and how each is wired in |
| [Input](docs/input.md) | The L3 + R3 close helper and the phone as the DS, 3DS and GamePad bottom screen |
| [Shared ROM folder](docs/shared-roms.md) | Mounting the games share and linking it into the EmuDeck roms folders |
| [Steam game shortcuts](docs/steam-games.md) | Every game in Steam with pinned titles and art, and how to fix a wrong one |
| [Known issues and lessons](docs/known-issues.md) | Open problems, and how the suite works around Steam and emulator quirks |
| [Windows](docs/windows.md) | The same stack on Windows: the suite installer, the L3 + R3 helper, autologin, wake, apps |

## Support

* Ask questions and show your setup in the [HTPC Forum Discord](https://discord.gg/YXcTSfVxvC).
* Report bugs as [GitHub issues](https://github.com/jsphgei-dot/htpc-suite/issues), with the logs that **Where things are** in the suite window lists.

## Contributing

Pull requests are welcome. Before you commit:

* Run `git config core.hooksPath .githooks` once in your clone. The hooks run the unit tests and the format check on every commit and check commit messages, and CI runs the same checks on Linux and Windows.
* Run the unit tests with `python -m unittest discover -s shared/suite/tests` (PySide6 and evdev from `shared/requirements.txt`).
* Format Python with `ruff format` (settings in `ruff.toml`).
* Write commit messages as lowercase [Conventional Commits](https://www.conventionalcommits.org), like `fix: keep the share mounted after sleep`.

## Verification

* **Releases are signed.** Every Stable release is a signed git tag, and on the Stable channel the suite installs an update only when its tag is signed by a key in [`shared/suite/release-signers`](shared/suite/release-signers).
* **Patched builds are signed.** The patched Azahar and Sunshine are installed only when their SSH signature matches the key in [`linux/suite/htpc-suite-helper`](linux/suite/htpc-suite-helper), and [`shared/suite/release-pins`](shared/suite/release-pins) names the exact release each suite version installs.
* **Packages are pinned.** Every Python package comes from [`shared/requirements.txt`](shared/requirements.txt) with its hashes, and the suite's own Python download is checked against a known hash.
* **Moonlight HTPC** releases are signed with one key, so Android installs an update only over the app it came from.

## Projects it uses

**This project:**

| Repo | What it is |
|---|---|
| [`htpc`](https://github.com/jsphgei-dot/htpc-suite) (this repo) | HTPC Suite: the tray app, its installers, every part and the setup guide |

**Our forks:** patched builds the suite installs in place of the upstream release. Each one follows its upstream project's releases, and the suite installs only builds signed with its own key, or for the display driver the one build it names by its SHA-256.

| Repo | Upstream | What it changes | Used by |
|---|---|---|---|
| [`azahar-htpc`](https://github.com/jsphgei-dot/azahar-htpc) | [Azahar](https://github.com/azahar-emu/azahar) | The bottom screen on a second display, fixes for crashes on close, asynchronous shaders without texture glitches, and made up WiFi networks for games that look for them | Azahar, on Linux |
| [`sunshine-htpc`](https://github.com/jsphgei-dot/sunshine-htpc) | [Sunshine](https://github.com/LizardByte/Sunshine) | Streams one screen to the phone in portrait without the pointer, tells a paired phone how to join the PC's own WiFi network, and signed Linux AppImage and Windows builds | Phone bottom screen |
| [`moonlight-htpc`](https://github.com/jsphgei-dot/moonlight-htpc) | [Moonlight for Android](https://github.com/moonlight-stream/moonlight-android) | Installs beside the official Moonlight as Moonlight HTPC: streams upright when the PC's screen is portrait, pairs by QR code, joins the PC's WiFi network from the PC list, sends the phone's motion and updates itself | The phone that shows the bottom screen |
| [`virtual-display-htpc`](https://github.com/jsphgei-dot/virtual-display-htpc) | [Virtual Display Driver](https://github.com/VirtualDrivers/Virtual-Display-Driver) | Adds no screen until a game asks for one, and takes it away when the game ends or crashes | Sunshine, on Windows PCs with one screen |

**Upstream projects, and which ones HTPC Suite ships:**

HTPC Suite installs only what a part you switch on needs, and nothing until you switch it on.

*Installed by the suite* when you switch on the part named:

| Project | Part | Platform |
|---|---|---|
| [Steam](https://store.steampowered.com) | Steam | Linux (Fedora, Mint), Windows. Bazzite already has it |
| [EmuDeck](https://github.com/dragoonDorise/EmuDeck) | EmuDeck (opens EmuDeck's own setup) | Linux |
| [RetroArch](https://github.com/libretro/RetroArch), [Dolphin](https://github.com/dolphin-emu/dolphin), [PCSX2](https://github.com/PCSX2/pcsx2) | One part each | Linux (Flatpak), Windows (winget, Dolphin's beta release) |
| [melonDS](https://github.com/melonDS-emu/melonDS) | melonDS | Linux (Flatpak), Windows (a patched build, [melonds-htpc](https://github.com/jsphgei-dot/melonds-htpc)) |
| [Cemu](https://github.com/cemu-project/Cemu) | Cemu | Linux (Flatpak), Windows (a patched build, [cemu-htpc](https://github.com/jsphgei-dot/cemu-htpc)) |
| [Azahar](https://github.com/azahar-emu/azahar) | Azahar | Linux (Flatpak, then a patched build), Windows (winget) |
| [Switchfin](https://github.com/dragonflylee/switchfin) | Switchfin | Linux, Windows |
| [evdevhook2](https://github.com/v1993/evdevhook2) | Motion controls | Linux |
| [SDL](https://github.com/libsdl-org/SDL) | Motion controls | Windows |
| [WinFsp](https://winfsp.dev) | Game streaming cache | Windows |
| [Sunshine](https://github.com/LizardByte/Sunshine) (our patched fork, [sunshine-htpc](https://github.com/jsphgei-dot/sunshine-htpc)), krfb's virtual screen | Phone bottom screen | Linux |
| [ViGEmBus](https://github.com/nefarius/ViGEmBus) | Virtual test controller | Windows |
| [python-evdev](https://github.com/gvalkov/python-evdev) | The installer, for L3 + R3 close and controller input | Linux (Fedora, Mint). Bazzite already has it |
| [python-build-standalone](https://github.com/astral-sh/python-build-standalone), [PySide6](https://doc.qt.io/qtforpython-6/), [evdev-binary](https://pypi.org/project/evdev-binary/) | The suite's own Python, always installed | Linux (x86_64) |

*Used by the suite, but you set these up yourself:*

| Project | What for |
|---|---|
| Flatpak with [Flathub](https://flathub.org) | Where the Linux emulators and apps come from |
| [Moonlight HTPC](https://github.com/jsphgei-dot/moonlight-htpc) or [Moonlight](https://moonlight-stream.org) on the phone | Phone bottom screen |
| [Tailscale](https://github.com/tailscale/tailscale) | Optional. Reaching the shared ROM folder by device name from any network |
| [SteamGridDB](https://www.steamgriddb.com) | Art for Steam game shortcuts. Needs your own API key |

## License

The suite is free software under the [GNU General Public License version 3](LICENSE). `shared/suite/mfusepy.py` is a copy of [mfusepy](https://github.com/mxmlnkn/mfusepy) and keeps its own ISC license in the file header. Every program the suite installs, like Steam, and the emulators, comes from its own publisher under its own license and is not part of this repo.

## Legal notices

* **No games, BIOS or firmware are included.** The suite only links and launches files you already have. Use only games, BIOS and firmware files you own and have the right to use where you live.
* **Not affiliated.** This project is not made by, affiliated with or endorsed by Valve, Microsoft, Nintendo, Sony or any emulator project. Their names and trademarks belong to their owners and appear here only to say what the suite works with.
* **No warranty.** The suite changes system settings and runs some steps as root. It comes with no warranty, as the license explains. Read what a part does before you turn it on.

## AI assistance

This code was made with AI assistance and reviewed by its author.
