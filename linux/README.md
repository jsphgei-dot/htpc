# Linux configs

Copies of everything hand made on the Linux (Bazzite) machine that no package or installer restores. Secrets are removed: the Steam ID in the controller layouts is zeroed, the RetroAchievements login in the EmuDeck settings is blanked, the Steam account is left out of the SRM settings, and the shared folder login is never stored in the repo.

## Installing

```
linux/install.sh                          # install or update the suite and the HTPC Suite tray app
linux/install.sh --list                   # every part and whether it is on
linux/install.sh --enable dolphin,rom-links   # install or switch on parts by name
linux/install.sh --disable phone-screen   # uninstall or switch off parts
linux/install.sh --all                    # every part at once
linux/install.sh --rom-share //SERVER/ROMs    # the shared ROM folder, asks for its login
linux/install.sh --sgdb-key KEY           # SteamGridDB key for the Steam game art
linux/install.sh --vnc-box                # the distrobox and VNC password for the phone bottom screen
linux/install.sh --kiosk DIR              # take the YouTube TV kiosk from this checkout
linux/install.sh --kiosk-zip FILE         # or from a downloaded youtube-tv-kiosk-linux.zip release
linux/install.sh --kargs                  # also add the kernel arguments listed at the bottom
linux/install.sh --uninstall              # put back everything the suite changed
linux/build-installer.sh                  # build dist/htpc-suite-setup.run, the single file installer
```

`build-installer.sh` packs the suite, the YouTube TV kiosk from its checkout next to this repo (so unreleased kiosk fixes ship) and uBlock Origin from the kiosk's latest release into one self extracting file. Opened with no options it installs the suite and opens the HTPC Suite window; any `install.sh` option passes through, like `./htpc-suite-setup.run --uninstall`. Started by a double click, it opens a terminal for the password prompt.

Run it as your normal user. It asks for sudo for the system files, and paths are rewritten for whoever runs it. Options combine, and a rerun with new options keeps every earlier choice.

**Everything is opt in.** A plain install switches nothing on. It stages each part so the tray app or `--enable` can switch it on, and anything the machine already had set up keeps working and shows as on. Switching a part on keeps whatever file it replaces as `<file>.htpc-suite.bak`.

**Uninstall puts the machine back how it was.** The suite records each part's state before it first changed it. Uninstall returns every part to that state: programs it installed are uninstalled, programs you already had stay, replaced files come back, and the fstab line or Steam shortcuts it set aside are restored. Config files you edited (`~/.config/htpc-suite/`) and the ROM links in `~/Emulation/roms` are your data, so they stay.

**Running it again updates an existing install.** It refreshes the tray app and every part that is switched on, restarts the tray app and a running `l3r3-quit` so the new versions take effect, and keeps every on and off choice. It only touches files the suite put there, so a hand made file (like a kiosk symlink into a dev checkout) is left alone until you switch that part on. Emulator settings, SRM parsers and the editable configs are placed once and never overwritten by an update, so changes made inside an emulator stick.

The YouTube TV kiosk comes from the [`youtube-tv-kiosk`](https://github.com/jsphgei-dot/youtube-tv-kiosk) checkout next to this repo (`../youtube-tv-kiosk`) when there is one, otherwise from its latest release. uBlock Origin is only in the release zip. The repo is private, so downloading it needs `gh auth login` or `--kiosk-zip`. Without either, the installer warns and the kiosk runs without uBlock Origin.

Steam controller layouts are not installed, since they need your Steam account. On Bazzite, PySide6 goes into a venv under `~/.local/share/htpc-suite/` so nothing is layered. On plain Fedora it comes from `dnf`.

## HTPC Suite tray app

The tray app is [`shared/suite/`](../shared/suite/), the same code on Linux and Windows. The window has three groups:

* **Programs** have an Install button that greys out to "Installed", with a trash icon beside it to uninstall (after a confirm): Switchfin, RetroArch, Dolphin, melonDS, Azahar, PCSX2 and Cemu from Flathub per user (no password, each with the folder access it needs), and Steam ROM Manager as an AppImage from its latest release.
* **Games** are checkboxes: Shared ROM folder ([details](../docs/shared-roms.md)), ROM library links, Steam game shortcuts ([details](../docs/steam-games.md)), Emulator settings, EmuDeck couch fixes, Phone bottom screen, Steam ROM Manager parsers and the ES-DE emulator rules.
* **System** are checkboxes: L3 + R3 quit, Steam Big Picture at login, the YouTube TV kiosk, autologin, USB wake, the controller wake rule, the emulation drive link and CPU power readings. The two wake switches also need USB wake from S3 sleep turned on in the BIOS or UEFI setup, which the window notes under each one.

Parts that need details (the share login, the SteamGridDB key) ask for them in a small dialog. Closing the window hides it to the system tray. Click the tray icon to bring it back, or right click it to flip a part or quit. It starts hidden at login and is in the app menu as **HTPC Suite**.

Every change in the window runs the same `htpc-suite --enable` or `--disable` command the installer uses, so the two never disagree. Each switch is the real system state (a systemd unit enabled or not, a file in place or not, a flatpak installed or not), so choices persist across reboots and the window always shows what the machine is actually doing. System level switches go through `suite/htpc-suite-helper`, a root owned script that only accepts a fixed list of components. It runs through `pkexec`, and a polkit rule (`suite/49-htpc-suite.rules`) lets only the installing user, at the local active session, run it without a password. From a terminal or over SSH it uses sudo instead.

`tests/e2e/run.sh` tests all of this in a throwaway Fedora 44 systemd container with podman (it needs the kiosk checkout next to this repo, and `gh` logged in or `KIOSK_ZIP` pointing at the release zip). The sources are copied into the container rather than mounted, so nothing on the host gets relabeled for SELinux. It installs; drives every part from the installer, including the shared folder (with a seeded fstab mount), ROM links against a fake share and Steam shortcuts against a fake Steam and SteamGridDB; drives the tray icon and window; restarts the container as a reboot and checks the choices held; reruns the installer as an update; then uninstalls and checks the machine is back how it started. `python -m unittest discover -s shared/suite/tests` runs the unit tests for the shared code.

### Todo

* **Prism Launcher** as a program, with its Minecraft instance as a Steam shortcut. The shortcut launches one instance by its ID, which differs per machine.

| File | Installed at | What it does |
|---|---|---|
| `kwin/htpc-window-rules.kwinrules` | merged into `~/.config/kwinrulesrc` | Emulator window placement: games fullscreen on the TV, bottom screens on the laptop panel. The **Emulator window rules** part |
| `bin/l3r3-quit.py` | `~/.local/bin/` | Closes the focused window on L3 + R3. See [Input](../docs/input.md) |
| `systemd-user/l3r3-quit.service` | `~/.config/systemd/user/` | Runs it for the graphical session |
| `bin/retroarch-xcb-wrapper.sh` | `~/bin/` | Keeps ES-DE waiting while a RetroArch game runs (the Flatpak launcher exits early) |
| `systemd-user/rom-links.*` | `~/.config/systemd/user/` | Runs `htpc-rom-links` 2 minutes after login and every 15 minutes. See [Shared ROM folder](../docs/shared-roms.md) |
| `emulators/*` | Each emulator's config folder (Flatpak or `~/.config`) | Tuned settings for Dolphin, melonDS, PCSX2, Azahar and Cemu. See [Apps](../docs/apps.md#emulators) |
| `srm/*.json` | `~/.config/steam-rom-manager/userData/` | The ten Steam ROM Manager parsers for the shared folder systems, with the Steam account left out |
| `emudeck/htpc-couch.sh` | `~/.config/EmuDeck/`, sourced from `settings.sh` | XWayland and generic pad settings for every EmuDeck launcher, plus the phone bottom screen hook |
| `bin/ds-bottom-screen`, `bin/ds-phone-*` | `~/.local/bin/` | Phone as the DS, 3DS and GamePad bottom screen, with the 50 ms tap relay. See [Input](../docs/input.md#phone-as-the-ds-3ds-and-gamepad-bottom-screen) |
| `systemd-user/ds-phone-vnc.service` | `~/.config/systemd/user/` | Shares the bottom screen window while a game runs |
| `es-de/custom_systems/*.xml` | `~/ES-DE/custom_systems/` | ES-DE system and emulator rules, including pointing RetroArch at the wrapper |
| `udev/99-controller-wakeup.rules` | `/etc/udev/rules.d/` | Lets the wired PowerA Xbox Series X controller wake the laptop. Its Bluetooth adapter rule (meant for the 8BitDo) does nothing, since the 8BitDo can't wake it. See [Wake from suspend](../docs/boot-to-couch.md#wake-from-suspend) |
| `udev/99-powercap.rules` | `/etc/udev/rules.d/` | Makes CPU energy readings readable without root (for performance overlays) |
| `systemd-system/usb-wake.service` | `/etc/systemd/system/` | Fixed version of the USB wake unit |
| `systemd-system/ballin-symlink.*` | `/etc/systemd/system/` | Links the external "Ballin" drive to the path EmuDeck expects |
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
