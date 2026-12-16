# Linux configs

Copies of everything hand made on the Linux (Bazzite) machine that no package or installer restores. Secrets are removed: the Steam ID in the controller layouts is zeroed, the RetroAchievements login in the EmuDeck settings is blanked, and the shared folder login is never stored in the repo.

## Installing

```
linux/install.sh                          # install or update the suite and the HTPC Suite tray app
linux/install.sh --list                   # every part and whether it is on
linux/install.sh --enable dolphin,rom-links   # install or switch on parts by name
linux/install.sh --disable phone-screen   # uninstall or switch off parts
linux/install.sh --all                    # every part at once
linux/install.sh --rom-share //SERVER/ROMs    # the shared ROM folder, asks for its login
linux/install.sh --sgdb-key KEY           # SteamGridDB key for the Steam game art
linux/install.sh --enable phone-screen   # turns on the phone bottom screen, which installs the suite's Sunshine
linux/install.sh --kiosk DIR              # take the YouTube TV kiosk from this checkout
linux/install.sh --kiosk-zip FILE         # or from a downloaded youtube-tv-kiosk-linux.zip release
linux/install.sh --kargs                  # also add the kernel arguments listed at the bottom
linux/install.sh --uninstall              # put back everything the suite changed
linux/build-installer.sh                  # build dist/htpc-suite-setup.run, the single file installer
linux/dev-gui.sh                          # open the window from this checkout, Ctrl+C closes it and brings the tray app back
```

**A setup profile skips the typing.** Put the parts to turn on and their details in `~/.config/htpc-suite/provision.toml`, and the share password and SteamGridDB key in `credentials.toml` beside it, readable only by you (`chmod 600`). A first install with no part options then turns those parts on by itself, and `htpc-suite --provision` does the same later. Both files stay outside the repo and survive an uninstall. `shared/provision.example.toml` shows the format.

`build-installer.sh` packs the suite, the YouTube TV kiosk from its checkout next to this repo (so unreleased kiosk fixes ship) and uBlock Origin from the kiosk's latest release into one self extracting file. Opened with no options it installs the suite and opens the HTPC Suite window; any `install.sh` option passes through, like `./htpc-suite-setup.run --uninstall`. Started by a double click, it opens a terminal for the password prompt.

Run it as your normal user. It asks for sudo for the system files, and paths are rewritten for whoever runs it. Options combine, and a rerun with new options keeps every earlier choice.

**Everything is opt in.** A plain install switches nothing on. It stages each part so the tray app or `--enable` can switch it on, and anything the machine already had set up keeps working and shows as on. Switching a part on keeps whatever file it replaces as `<file>.htpc-suite.bak`.

**Uninstall puts the machine back how it was.** The suite records each part's state before it first changed it. Uninstall returns every part to that state: programs it installed are uninstalled, programs you already had stay, replaced files come back, and the fstab line or Steam shortcuts it set aside are restored. Config files you edited (`~/.config/htpc-suite/`) and the ROM links in `~/Emulation/roms` are your data, so they stay.

**Running it again updates an existing install.** It refreshes the tray app and every part that is switched on, restarts the tray app and a running `l3r3-quit` so the new versions take effect, and keeps every on and off choice. It only touches files the suite put there, so a hand made file (like a kiosk symlink into a dev checkout) is left alone until you switch that part on. Emulator settings and the editable configs are placed once and never overwritten by an update, so changes made inside an emulator stick.

**The tray app checks for updates** two minutes after login and every six hours: HTPC Suite itself (its git checkout), the YouTube TV kiosk (its checkout or release), Flatpak updates for the parts that are on, and Brave and AntiMicroX for the kiosk. When something is new it sends one notification and swaps the controller icon for an update icon. Right click it and pick **Update now** to install everything in the background: Flatpaks update in place, the suite and kiosk checkouts are pulled (fast forward only) and `install.sh --from-tray` reinstalls with no terminal, then restarts the tray app and reports how it went. A password is asked for only when root owned files changed. A program that is open when its update lands is closed and started again, so it runs the new version. One that Steam started, like the kiosk or a game, starts again through Steam with its controller layout, and an unsaved game is lost. A program that won't close keeps running the old version. `htpc-suite --check` and `htpc-suite --update-all` do the same from a terminal.

**Panel in Steam** (System) puts an HTPC Suite panel in Big Picture's quick access menu through [Decky Loader](https://decky.xyz), so it works with a controller: the Steam account whose saves are on the machine, the last save sync and a Sync now button, a Keep this machine's or Use the shared copy choice for each save conflict, how far the game streaming cache has copied the game in play, and the updates the tray found with an Update now button. It also shows toasts for new save conflicts and updates. The plugin's backend runs as the user and only calls the suite's commands. Because Decky's plugin folder is root owned, the root helper copies the panel there, but only from the root owned copy `install.sh` stages in `/usr/local/share/htpc-suite/decky`, never with Decky's run as root flag, and never through a plugin folder that was swapped for a link. The source is `linux/decky/htpc-suite` (`npm install && npm run build` rebuilds `dist/index.js`, which is kept in git).

The YouTube TV kiosk comes from the [`youtube-tv-kiosk`](https://github.com/jsphgei-dot/youtube-tv-kiosk) checkout next to this repo (`../youtube-tv-kiosk`) when there is one, otherwise from its latest release. uBlock Origin is only in the release zip. The repo is private, so downloading it needs `gh auth login` or `--kiosk-zip`. Without either, the installer warns and the kiosk runs without uBlock Origin.

Steam controller layouts are not installed, since they need your Steam account. The suite runs on its own Python: a pinned standalone CPython (`RUNTIME_PY` in `install.sh`) in `~/.local/share/htpc-suite/runtime/`, with PySide6 and evdev from `shared/requirements.txt`. The download and every package are checked against pinned hashes. The tray app, the `htpc-*` commands and L3 + R3 close use it, so an OS update that moves `/usr/bin/python3` to a new version (Bazzite 45 went from 3.14 to 3.15) can't take their packages away. Changing the pins installs a new runtime next to the old one, and old ones are removed once nothing runs on them. The root helper stays on the system Python, since root must never run a program from a folder the user can write to. If the download fails, the last runtime is kept, and without one the installer falls back to the system Python (a venv on Bazzite, `dnf` on plain Fedora).

## HTPC Suite tray app

The tray app is [`shared/suite/`](../shared/suite/), the same code on Linux and Windows. The window has three groups:

* **Programs** have an Install button that greys out to "Installed", with a trash icon beside it to uninstall (after a confirm): Switchfin, RetroArch, Dolphin, melonDS, Azahar, PCSX2 and Cemu from Flathub per user (no password, each with the folder access it needs).
* **Games** are checkboxes: Shared ROM folder ([details](../docs/shared-roms.md)), ROM library links, Steam game shortcuts ([details](../docs/steam-games.md)), Emulator settings, EmuDeck couch fixes, Emulator window rules and Phone bottom screen.
* **System** are checkboxes: L3 + R3 close, Steam Big Picture at sign in, Screen stays on (no dimming or screen off on mains power, so the TV never needs the keyboard to wake), the YouTube TV kiosk, autologin, USB wake and the controller wake rule. The two wake switches also need USB wake from S3 sleep turned on in the BIOS or UEFI setup, which the window notes under each one.

Parts that need details (the share login, the SteamGridDB key) ask for them in a small dialog. Closing the window hides it to the system tray. Click the tray icon to bring it back, or right click it to flip a part or quit. It starts hidden at login and is in the app menu as **HTPC Suite**.

Every change in the window runs the same `htpc-suite --enable` or `--disable` command the installer uses, so the two never disagree. Each switch is the real system state (a systemd unit enabled or not, a file in place or not, a flatpak installed or not), so choices persist across reboots and the window always shows what the machine is actually doing. System level switches go through `suite/htpc-suite-helper`, a root owned script that only accepts a fixed list of components. It runs through the elevator (`suite/htpc-suite-elevator.py`): the first system change asks for the password once through `pkexec`, which starts a small root process that runs only that helper, only for the user who started it. Every system change after that, like the rest of a setup, uses it without asking again, and it quits after 10 minutes with nothing to do. Its socket is `/run/htpc-suite/elevator.sock`, readable only by that user. A polkit rule (`suite/49-htpc-suite.rules`) also lets the installing user run the helper with no password at all from a local active session, and start `htpc-share-heal.service` from anywhere, so a game launch from Steam can reconnect the shared ROM folder. The tray app runs outside the login session, so the first rule usually doesn't match it and the elevator is what saves the prompts. From a terminal or over SSH it uses sudo instead.

`tests/e2e/run.sh` tests all of this in a throwaway Fedora 44 systemd container (`DISTRO=mint` runs it on Linux Mint 22 with LightDM, `DISTRO=fedora-sddm` on Fedora with SDDM) with podman (it needs the kiosk checkout next to this repo, and `gh` logged in or `KIOSK_ZIP` pointing at the release zip). The sources are copied into the container rather than mounted, so nothing on the host gets relabeled for SELinux. It installs; drives every part from the installer, including the shared folder (with a seeded fstab mount), ROM links against a fake share and Steam shortcuts against a fake Steam and SteamGridDB; drives the tray icon and window; restarts the container as a reboot and checks the choices held; reruns the installer as an update; then uninstalls and checks the machine is back how it started. `python -m unittest discover -s shared/suite/tests` runs the unit tests for the shared code.

### Todo

* **Prism Launcher** as a program, with its Minecraft instance as a Steam shortcut. The shortcut launches one instance by its ID, which differs per machine.

| File | Installed at | What it does |
|---|---|---|
| `kwin/htpc-window-rules.kwinrules` | merged into `~/.config/kwinrulesrc` | Emulator window placement: games fullscreen on the TV, bottom screens on the laptop panel. The **Emulator window rules** part |
| `bin/l3r3-quit.py` | `~/.local/bin/` | Closes the focused window on L3 + R3. See [Input](../docs/input.md) |
| `bin/htpc-emu` | `~/.local/bin/` | Starts an emulator flatpak for a Steam game shortcut, with the EmuDeck couch fixes when they are on. See [Steam game shortcuts](../docs/steam-games.md) |
| `systemd-user/l3r3-quit.service` | `~/.config/systemd/user/` | Runs it for the graphical session |
| `systemd-user/rom-links.*` | `~/.config/systemd/user/` | Runs `htpc-rom-links` 2 minutes after login and every 15 minutes. See [Shared ROM folder](../docs/shared-roms.md) |
| `emulators/*` | Each emulator's config folder (Flatpak or `~/.config`) | Tuned settings for Dolphin, melonDS, PCSX2, Azahar and Cemu. See [Apps](../docs/apps.md#emulators) |
| `emudeck/htpc-couch.sh` | `~/.config/EmuDeck/`, sourced from `settings.sh` | XWayland and generic pad settings for every EmuDeck launcher, plus the phone bottom screen hook |
| `bin/ds-bottom-screen`, `bin/ds-phone-screen` | `~/.local/bin/` | Phone as the DS, 3DS and GamePad bottom screen, streamed with Sunshine. See [Input](../docs/input.md#phone-as-the-ds-3ds-and-gamepad-bottom-screen) |
| `systemd-user/ds-phone-screen.service` | `~/.config/systemd/user/` | Streams the bottom screen while a game runs |
| `udev/99-controller-wakeup.rules` | `/etc/udev/rules.d/` | Lets the wired PowerA Xbox Series X controller wake the laptop. Its Bluetooth adapter rule (meant for the 8BitDo) does nothing, since the 8BitDo can't wake it. See [Wake from suspend](../docs/boot-to-couch.md#wake-from-suspend) |
| `systemd-system/usb-wake.service` | `/etc/systemd/system/` | Fixed version of the USB wake unit |
| `etc/plasmalogin.conf` | `/etc/` | Autologin into Plasma |
| `steam-autostart.desktop` | `~/.config/autostart/steam.desktop` | Starts Steam in Big Picture at login |
| [`../shared/steam-controller-layouts/`](../shared/steam-controller-layouts/)`<shortcut>/*.vdf` | `~/.local/share/Steam/steamapps/common/Steam Controller Configs/<account>/config/<shortcut>/` | Steam Input layouts for non Steam shortcuts, which Steam Cloud doesn't back up |
| [`../shared/antimicrox/xbox.gamecontroller.amgp`](../shared/antimicrox/) | `~/Documents/` | An older AntiMicroX profile, not used by anything now. Kept for reference |
| `emudeck/settings.sh` | `~/.config/EmuDeck/` | EmuDeck's choices (paths, emulators, options), for reference. Not installed. Fill the RetroAchievements fields back in after restoring |
| `inventory.sh` | (run from the repo) | Regenerates [`inventory-snapshot.md`](inventory-snapshot.md) from the live system: names and versions only, nothing identifying |

The YouTube TV kiosk's script, extension and AntiMicroX profile live in the [`youtube-tv-kiosk`](https://github.com/jsphgei-dot/youtube-tv-kiosk) repo.

## Kernel arguments

Two kernel arguments were added by hand and aren't set by any Bazzite recipe. Re-add them after a reinstall:

```
rpm-ostree kargs --append-if-missing=bluetooth.disable_ertm=1 --append-if-missing=pcie_pme=nomsi
ujust manage-pcie-power        # sets pcie_port_pm=off
```

* `bluetooth.disable_ertm=1`: the usual fix for Xbox controllers pairing or dropping over Bluetooth.
* `pcie_pme=nomsi`: a common fix for unreliable suspend and wake on AMD laptops.
* `pcie_port_pm=off`: set through Bazzite's own `ujust manage-pcie-power`.
