# Feature set

What the HTPC suite can do today, in one place, with a link to the doc for each.

**Keep it current.** Every new part, tool or capability adds a line here in the same commit, and a removed one comes out. A unit test (`TestFeatureSet` in `shared/suite/tests/test_suite.py`) fails when a part in `suite_core.COMPONENTS` has no row here.

## What the suite is

One app, **HTPC Suite**, that sets up a PC as a couch gaming machine run from Steam Big Picture with a controller. It runs on Linux (Bazzite, Fedora, Linux Mint; KDE Plasma for the window parts) and Windows. Every feature is a part with a tick box in the suite window (the tray app), grouped Programs, Games and System. The same parts can be switched on and off from the installer's command line. Each part records what it changed, so switching it off or uninstalling puts things back. A **Set up this PC** checklist at the top of the window links the first parts to turn on until they all are. Uninstalling stops before removing anything if a part can't be put back, and copies save and settings backups to Documents first.

## Parts

Platforms: **L** Linux, **W** Windows.

### Programs

| Part | Key | On | What it gives you | How it's installed | Doc |
|---|---|---|---|---|---|
| Steam | `steam` | L W | Big Picture, where everything is used from | Comes with Bazzite, RPM Fusion on Fedora; winget `Valve.Steam`. Replaces Flatpak Steam with native Steam | `docs/boot-to-couch.md` |
| Sunshine | `sunshine` | L W | Game streaming host, the suite's own signed sunshine-htpc build that Phone bottom screen streams with. It only runs while a game streams to the phone or its page is open. **Use a virtual screen when this PC has one screen** (on by default) gives the bottom screen a screen only the phone shows: Plasma's krfb on Linux, the suite's `virtual-display-htpc` driver on Windows | The release named in `shared/suite/release-pins`, unpacked into the suite's own folder | `docs/input.md` |
| EmuDeck | `emudeck` | L | Emulator launchers and folders the Linux game parts build on | Opens EmuDeck's own setup | `docs/apps.md` |
| Switchfin | `switchfin` | L W | Jellyfin client for controllers | Flatpak in the suite's own `htpc-suite` installation; on Windows the suite's own copy from its GitHub releases (its settings stay in `%LOCALAPPDATA%\Switchfin`) | `docs/apps.md` |
| RetroArch | `retroarch` | L W | NES, SNES, N64, Game Boy, Game Boy Color, GBA | Flatpak in the suite's own `htpc-suite` installation; on Windows the suite's own portable copy of the stable build from libretro's buildbot | `docs/apps.md`, `docs/windows.md` |
| Dolphin | `dolphin` | L W | GameCube, Wii | Flatpak in the suite's own `htpc-suite` installation; on Windows the suite's own portable copy of Dolphin's beta release | `docs/apps.md`, `docs/windows.md` |
| melonDS | `melonds` | L W | DS | Flatpak in the suite's own `htpc-suite` installation; on Windows the suite's own portable copy of the patched `melonds-htpc` build, which takes the phone's microphone | `docs/apps.md`, `docs/windows.md` |
| Azahar | `azahar` | L W | 3DS | Flatpak in the suite's own `htpc-suite` installation, then swapped for the signed patched build from `azahar-htpc`; on Windows the suite's own portable copy of the same patched build, signed too | `docs/apps.md`, `docs/windows.md` |
| PCSX2 | `pcsx2` | L W | PS2 | Flatpak in the suite's own `htpc-suite` installation; on Windows the suite's own portable copy from PCSX2's GitHub releases | `docs/apps.md`, `docs/windows.md` |
| Cemu | `cemu` | L W | Wii U | Flatpak in the suite's own `htpc-suite` installation; on Windows the suite's own portable copy of the patched `cemu-htpc` build, which takes the phone's microphone for the GamePad | `docs/apps.md`, `docs/windows.md` |
| Virtual test controller | `vigembus` | W | Virtual Xbox 360 pad for automated Steam Input tests | winget ViGEmBus | `CLAUDE.md` |

### Games

| Part | Key | On | What it gives you | Doc |
|---|---|---|---|---|
| Shared ROM folder | `rom-share` | L W | Mounts an SMB share of games (on another PC, reached over Tailscale by device name) at `~/Emulation/roms-share`. Mounts on use, retries and heals itself after boot failures. Setup shows examples, takes a pasted `\\server\share` path, lists the PCs on Tailscale, and signs in once before saving to name a wrong server, share name or password. **Use a share file** fills it in from the `htpc-share.zip` that `linux/share-setup.sh` or `windows/share-setup.ps1` writes on the PC with the games, after sharing its folder (read only games, writable `Saves` and `HTPC Suite`, firewall, Tailscale, `--undo`). The guide also serves each script as `share-uninstall.sh` and `share-uninstall.ps1`, which only undo the share | `docs/shared-roms.md` |
| ROM library links | `rom-links` | L W | Every 15 minutes, links games on the share into the emulator folders with clean names, by the rules in `rom-links.toml`. A link is never removed by a scan. Missing games wait for review in the suite window, and starting one shows a banner to remove or keep its link. Removing backs up its saves, art, shortcut details and playtime to `removed-game-links` | `docs/shared-roms.md` |
| Safe updates | `update_guard.py` | L W | A failed update returns to the previous version, shows a banner and isn't offered again. On Linux an update stopped by a missing password, or by a password dialog that needs a restart after a system upgrade, goes back and is offered again. Stable checks release signatures once a key is listed in `release-signers`, what runs as root is pinned by hash, saves are flushed to disk, and each save keeps its five newest backups |
| Steam game shortcuts | `steam-games` | L W | A Steam shortcut per game with pinned titles, SteamGridDB art and collections, including 3DS games installed into Azahar, which are linked by title ID | `docs/steam-games.md` |
| Game streaming cache | `rom-stream` | L W | Games start from the share at once and copy to disk while played, so a dropped network doesn't stop them. Cache limit, and games picked to keep. FUSE on Linux, WinFsp on Windows | `docs/shared-roms.md` |
| Save sync | `save-sync` | L W | Saves for all six emulators synced through a `Saves` folder on the share, before and after each game, with conflict prompts. Save states stay local | `docs/shared-roms.md` |
| Emulator settings | `emulator-settings` | L W | Tuned controller, display and path settings for the six emulators. On Linux they live in a settings profile of the suite's own in `~/.var/app/<app>/htpc/config`, which `htpc-emu` points couch games at, and on Windows they are merged into the suite's portable copies. NES, SNES, N64, Game Boy and Game Boy Color console bezels with an American or Japanese choice and an off switch (untested on Windows). Turning it off on Linux waits for the emulators to close and keeps a copy of the profiles in `settings-backups` | `docs/apps.md` |
| Emulator window rules | `window-rules` | L | KWin rules: games full screen on the TV, DS, 3DS and GamePad bottom screens on the laptop panel | `docs/input.md` |
| EmuDeck couch fixes | `emudeck-couch` | L | Keeps Steam controller layouts in emulators, runs the phone bottom screen | `docs/input.md` |
| Motion controls | `motion` | L W | Gyro from Switch, DualShock 4 or DualSense pads to Azahar and Cemu (DSU on `127.0.0.1:26760`), through evdevhook2 on Linux and the suite's SDL motion server on Windows | `docs/input.md` |
| Phone bottom screen | `phone-screen` | L W | DS, 3DS and GamePad bottom screen on a phone with Moonlight, touch included, streamed by the suite's own patched Sunshine (no setup in Sunshine; a game shows a QR code the phone scans to pair Moonlight HTPC (**Show the pairing QR code when a game starts** turns that off), or **Pair a phone** takes a PIN; **Open Sunshine page** opens Sunshine signed in) over WiFi, Tailscale or USB tethering. **Show both screens on the phone** (by default, per game, or for the games on the touch list `touch-games.txt` on the game share) streams both DS and 3DS screens in portrait to Moonlight HTPC, the suite's Moonlight for Android (`jsphgei-dot/moonlight-htpc`). On Windows, `play.py` streams the second screen the bottom screen goes on while the game runs, a virtual one when there is no second, or the PC's only screen without either (both screens in portrait need the virtual one), and on both systems Sunshine itself is the motion server Azahar and Cemu read the phone's motion from. **Use a WiFi network for the phone** (on by default) runs the PC's own WiFi network while a downloaded game shows its bottom screen, so the stream skips the router: a second interface beside the home WiFi on Linux (`phone_hotspot.py`, the helper's `phone-hotspot` action), the Mobile hotspot on Windows with a firewall rule the helper adds. Moonlight HTPC joins it when the PC is selected. 3DS games can use the phone's microphone and cameras, DS games and the Wii U GamePad can hear its microphone | `docs/input.md` |

### System

| Part | Key | On | What it gives you | Doc |
|---|---|---|---|---|
| L3 + R3 close | `l3r3-quit` | L W | Both sticks close the focused window, or the whole emulator from its bottom screen window | `docs/input.md` |
| Steam Big Picture at sign in | `steam-autostart` | L W | Steam starts in Big Picture | `docs/boot-to-couch.md` |
| Xbox Game Bar off | `game-bar-off` | W | Xbox button goes to Steam | `docs/windows.md` |
| Steam Remote Play off | `remote-play-off` | L W | Steam never streams a game from another PC | `docs/boot-to-couch.md` |
| Set power state | `power-saving` | L W | A power state of the PC's own (its power profiles on Linux, its power plans or power modes on Windows) all the time, or one each while gaming (optionally Steam store games too), while watching (Switchfin, or an app marked media) and while idle, following what Steam runs. Any Steam app or shortcut can be marked game, media or neither | `docs/boot-to-couch.md` |
| Screen stays on | `screen-on` | L W | TV doesn't dim or turn off while only the controller is used, plugged in (KDE on Linux, every power plan on Windows) | `docs/boot-to-couch.md` |
| Automatic sign in | `autologin` | L W | Desktop sign in at startup (Plasma sign in screen, SDDM, LightDM; GDM untested). On Windows, local, Microsoft and domain accounts, with the password as an LSA secret | `docs/boot-to-couch.md` |
| Developer Mode | `developer-mode` | W | Lets the suite make links without admin rights | `docs/windows.md` |
| USB wake | `usb-wake` | L | USB devices wake the PC from sleep | `docs/boot-to-couch.md` |
| Controller wake rule | `controller-wake` | W | The wired controller wakes the PC from sleep | `docs/windows.md` |

## Tools and other capabilities

* **Installer:** `linux/install.sh` and `windows/install.ps1`, also built into a single installer (`linux/build-installer.sh`), rpm and deb packages with an **HTPC Suite setup** app menu entry and `htpc-suite-setup` command (`linux/build-packages.sh`), and a Windows setup program that lists HTPC Suite in Settings under Apps and uninstalls it from there (`windows/installer.iss`, Inno Setup). The `suite build` workflow (`.github/workflows/suite-build.yml`) builds all of them with each channel's build and publishes them on its GitHub release. The rpm and deb carry the suite's own Python, so a first install downloads nothing. Each adds its channel's signed repository: apt reads a flat repository on the channel's release (`tools/apt-index.sh`), and dnf reads metadata on the `packages` branch (`tools/rpm-repo.sh`, `tools/publish-dnf-repo.sh`) that points at the signed rpm on the release. Both are signed with the packages key (`linux/htpc-suite-packages.asc`, the `HTPC_PACKAGES_KEY` secret). Each Stable release is offered to winget from `windows/winget` when the `WINGET_TOKEN` secret is set. Flags switch parts on and off (`--enable`, `--rom-share`, `-Enable`, `-RomShare`).
* **Setup profile:** `htpc-suite --provision` turns on the parts listed in `~/.config/htpc-suite/provision.toml` with their details, taking passwords and keys from `credentials.toml`, which it refuses when other users can read it. A first install with no part options runs it by itself, so a new PC needs nothing typed in. Example in `shared/provision.example.toml`.
* **Suite updates:** the suite updates from signed builds that CI publishes, Nightly every evening the `nightly` branch moved and Stable with each release (`tools/build-suite.sh`, `.github/workflows/suite-build.yml`). The tray app downloads its channel's build, checks its signature against `release-signers`, swaps it into its own folder and installs it, and the update guard puts the previous build back if that fails. A build stays until its channel has a newer one. A PC installed from a git checkout elsewhere still updates by fast forwarding it, saving any local commits on a `wip/auto-*` branch on that PC first. **Update now** in **HTPC Settings** runs the update full screen with controller buttons on Linux and Windows, and starts what the update restarts outside the shortcut's Steam session. A PC installed with a package, the single file installer or a Windows setup keeps its build in the suite's own `source` folder and needs no Git or GitHub sign in. A suite folder that still holds a git copy becomes a build on its next update.
* **HTPC Settings:** a Steam shortcut (`settings_tv.py`, `htpc-settings` on Linux) that opens every part and setting of the suite full screen in the style of Big Picture's settings, on Linux and Windows. A sidebar holds Status, Programs, Games, System, Updates, Accessibility and About. The controller moves by where controls sit on screen (D-pad or left stick, held directions repeat), A selects, B goes back, LB and RB change pages, and a text box opens Steam's on screen keyboard. A focus ring slides between controls, pages fade in, and short tones play for moves, pages and switches. Text is sized from the screen height so it reads from across the room, and the Accessibility page sets Default, Large or Largest text, high contrast, reduced motion and sound effects (`settings-tv.json`). The shortcut's art ships in `shared/steam-art/htpc-settings` (drawn by `tools/make_settings_art.py`), and a manifest entry's `art_files` wins over SteamGridDB. Updating a program part runs `flatpak update` or `winget upgrade`, so programs move to the newest release on each channel. Versions are **not pinned**: two PCs match only when both channels have the same release. Linux Azahar follows the `azahar-htpc` release tag (now `2126.2-htpc1`, built on Flathub 2126.2).
* **Automatic Stable releases:** a signed `candidate/X.Y.Z-N` tag on `nightly` goes to Stable after 3 days when CI passed and no bug was reported (a GitHub issue labeled `bug`, or a new `BUG` row in `TESTING.md`). The daily `stable release` workflow (`tools/promote_candidate.py`) dates the changelog, tags it signed with the CI key and moves `stable` (`CLAUDE.md`).
* **The suite's own Python (Linux):** the installer puts a pinned, hash checked CPython 3.14 with PySide6 and evdev in `~/.local/share/htpc-suite/runtime/`, and the tray app, the `htpc-*` commands and L3 + R3 close run on it, so OS Python upgrades can't break them (`linux/README.md`).
* **Pinned packages, checked on every commit:** every third party package is pinned with hashes in `shared/requirements.txt` for both installers. Unit tests fail on an import that isn't pinned, and a git hook (`.githooks/pre-commit`) and CI on Linux and Windows (`.github/workflows/tests.yml`) run them. `.githooks/commit-msg` holds commit messages to the commit style, and `.githooks/pre-push` stops a push whose commits carry personal details (names, emails, PC names, addresses) from a word list kept outside the repo.
* **Restart services:** a button in the tray app restarts the share mount, heal timer and other services.
* **Where things are:** a button in the tray app lists the suite's folders and logs (install, settings, checkouts, error logs, a log of every part turned on or off (`parts.log`), shared ROM folder, saves, cache) with an Open button each. Paths read as text and turn into links while Ctrl is held, and a Ctrl+click opens one.
* **Add-ons:** parts kept in their own repo. A folder in `add-ons` beside the installed suite holds an `add_on.py` that adds parts (`shared/suite/add_ons.py` lists what it can set) and a `stage.sh` or `stage.ps1` that the installer runs to bring in its files, with optional Steam shortcuts and controller layouts. A part that becomes an add-on moves over by itself on the next update (`shared/moved-add-ons`). An add-on that breaks is left out and reported, so it never stops the suite. There is no button to add one yet (`ROADMAP.md`).
* **Update channels:** Stable, the default, updates only to release tags through the `stable` branch. Nightly follows `nightly`. Set it in the suite window or with `htpc-suite --channel`. **Pause update checks** beside it stops the checks and notices the suite makes by itself, and **Check for updates** still works. Feature branch checkouts stay on their branch. Fixes can be backported to the current Stable as patch releases without the unreleased work on `nightly`. The release and backport rules are in the maintainer's private notes.
* **What's new:** a button in the tray app shows `shared/suite/CHANGELOG.md`, which both installers copy with the suite. The README links the same file.
* **Error banners:** issues show as a notification and a banner over Big Picture that never takes the focus. It closes on any controller button or D-pad press (read through evdev on Linux and XInput on Windows), a click, after 30 s or when its game closes. On KDE Wayland, where an active full screen window sits above every kept-above window, the banner runs as its own X11 window that the window manager leaves on top, so it shows over a full screen game without taking its focus. An add-on can keep its own error log, and the tray shows each new error from it the same way.
* **`play.py` (Windows):** starts each emulator game for Steam so Steam Input attaches, handles one or two screens, keeps focus on the game.
* **`steam_input_check.py` (Windows):** scripted launch tests and virtual pad tests.
* **`tools/gui_walk.py` and the `gui-qa` agent:** an off screen walk of HTPC Settings and every tray dialog through a fake controller, at the default look and at Largest text with high contrast, plus live control so an agent can drive it press by press and count the presses per task. The `gui-qa` agent scores each screen against Steam Big Picture, using reference screenshots kept in the maintainer's private notes repo.
* **`htpc-emu` and `htpc-x11-relay` (Linux):** every emulator game from a Steam shortcut starts through `htpc-emu`, which waits for the shared folder, runs the couch fixes and save sync, and routes the emulator's X11 connection through `htpc-x11-relay` so Steam's 64 bit client gives the game its controller layout.
* **`htpc-save-sync`, `htpc-rom-links`:** command line versions of save sync and the link rules (`status`, `sync`, `--dry-run`).
* **Root helper:** the Linux suite asks for root through `pkexec` only for the parts that need it.
* **Tests:** unit tests in `shared/suite/tests`, a Fedora container end to end test in `linux/tests/e2e/run.sh`.

## Infrastructure the suite already relies on

Useful when judging what a new idea would cost.

* **Tailscale** on every PC (`tailscaled`, from Homebrew on Linux). The share is reached by its Tailscale device name, so it works from any home without port forwarding.
* **SMB share** with a login, readable and writable by save sync. The suite installs nothing on the share PC itself.
* **Azahar ships `azahar-room`**, a standalone multiplayer room server, inside its Flatpak. The suite doesn't use it yet.

## Not built yet

The [roadmap](ROADMAP.md) lists what's planned, including:

* **Online play:** an Azahar room server on the share PC, then Dolphin and RetroArch netplay, with one player name and address in the suite set in every emulator. It needs every PC on the same emulator versions first.

## Limits worth knowing

* The window parts (`window-rules`, `phone-screen`) and `screen-on` need KDE Plasma on Linux. The phone screen on Windows uses the laptop screen beside a TV, a second screen, or the virtual screen under Sunshine. Without any of them it shows the PC's only screen.
* Steam Input only gives a game its layout when the emulator starts within about 11 to 15 s of the launch, and only to the focused window.
* Updates only install when someone starts one (tray, HTPC Settings or the Steam update shortcut), so PCs drift apart on versions.
* Save sync copies each emulator's save paths as they are, so two PCs with different save folder layouts (RetroArch core folders) don't see each other's saves.
* Open bugs are in the [GitHub issues](https://github.com/jsphgei-dot/htpc-suite/issues).
