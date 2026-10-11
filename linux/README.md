# Linux configs

Copies of everything hand made on the Linux (Bazzite) machine that no package or installer restores. Secrets are removed: the Steam ID in the controller layouts is zeroed, and the RetroAchievements login in the EmuDeck settings is blanked.

## Installing

```
linux/install.sh                  # install or update the suite and the HTPC Suite tray app
linux/install.sh --switchfin      # also install the Switchfin flatpak
linux/install.sh --kiosk DIR      # take the YouTube TV kiosk from this checkout
linux/install.sh --kiosk-zip FILE # or from a downloaded youtube-tv-kiosk-linux.zip release
linux/install.sh --kargs          # also add the kernel arguments listed at the bottom
linux/install.sh --uninstall
```

Run it as your normal user. It asks for sudo for the system files, and paths are rewritten for whoever runs it.

**Everything is opt in.** Installing switches nothing on. It stages each script so the tray app can switch it on, and anything the machine already had set up keeps working and shows as on. Switching a script on keeps whatever file it replaces as `<file>.htpc-suite.bak`, and uninstall puts those back, so the machine ends up as it was before the suite.

**Running it again updates an existing install.** It refreshes the tray app and every script that is switched on, restarts the tray app and a running `l3r3-quit` so the new versions take effect, and keeps every on and off choice. It only touches files the suite put there, so a hand made file (like a kiosk symlink into a dev checkout) is left alone until you switch that script on.

The YouTube TV kiosk comes from the [`youtube-tv-kiosk`](https://github.com/jsphgei-dot/youtube-tv-kiosk) checkout next to this repo (`../youtube-tv-kiosk`) when there is one, otherwise from its latest release. uBlock Origin is only in the release zip. The repo is private, so downloading it needs `gh auth login` or `--kiosk-zip`. Without either, the installer warns and the kiosk runs without uBlock Origin.

Steam controller layouts and EmuDeck settings are not installed, since they need your Steam account and RetroAchievements login. On Bazzite, PySide6 goes into a venv under `~/.local/share/htpc-suite/` so nothing is layered. On plain Fedora it comes from `dnf`.

## HTPC Suite tray app

`suite/htpc_suite.py` is a small window in two parts:

* **Programs** have an Install button that greys out to "Installed", with a trash icon beside it to uninstall (after a confirm). Switchfin installs from Flathub per user, so it needs no password. Add it to Steam as a non Steam game afterwards.
* **Scripts** are checkboxes: L3 + R3 quit, Steam Big Picture at login, the YouTube TV kiosk, the ES-DE emulator rules, autologin, USB wake, the controller wake rule, the emulation drive link and CPU power readings. The two wake switches also need USB wake from S3 sleep turned on in the BIOS or UEFI setup, which the window notes under each one. The kiosk also needs the Brave and AntiMicroX flatpaks, and the window says so if they are missing.

Closing the window hides it to the system tray. Click the tray icon to bring it back, or right click it to flip a script or quit. It starts hidden at login and is in the app menu as **HTPC Suite**.

Each switch is the real system state (a systemd unit enabled or not, a file in place or not, a flatpak installed or not), so choices persist across reboots and the window always shows what the machine is actually doing. System level switches go through `suite/htpc-suite-helper`, a root owned script that only accepts those fixed components. It runs through `pkexec`, and a polkit rule (`suite/49-htpc-suite.rules`) lets only the installing user, at the local active session, run it without a password.

`tests/e2e/run.sh` tests all of this in a throwaway Fedora 44 systemd container with podman (it needs the kiosk checkout next to this repo and `gh` logged in). It installs, drives the tray icon and window, switches every script both ways, installs and removes Switchfin (with a stand in for flatpak), restarts the container as a reboot, checks the choices held, reruns the installer as an update, then uninstalls and checks the machine is back how it started.

### Todo

* **Prism Launcher** as a program. It is only worth it once adding the game to Steam is easy too, since everything here runs from Big Picture. The same goes for adding Switchfin to Steam on install instead of by hand.

| File | Installed at | What it does |
|---|---|---|
| `bin/l3r3-quit.py` | `~/.local/bin/` | Closes the focused window on L3 + R3. See [Input](../docs/input.md) |
| `systemd-user/l3r3-quit.service` | `~/.config/systemd/user/` | Runs it for the graphical session |
| `bin/retroarch-xcb-wrapper.sh` | `~/bin/` | Keeps ES-DE waiting while a RetroArch game runs (the Flatpak launcher exits early) |
| `es-de/custom_systems/*.xml` | `~/ES-DE/custom_systems/` | ES-DE system and emulator rules, including pointing RetroArch at the wrapper |
| `udev/99-controller-wakeup.rules` | `/etc/udev/rules.d/` | Lets the wired PowerA Xbox Series X controller wake the laptop. Its Bluetooth adapter rule (meant for the 8BitDo) does nothing, since the 8BitDo can't wake it. See [Wake from suspend](../docs/boot-to-couch.md#wake-from-suspend) |
| `udev/99-powercap.rules` | `/etc/udev/rules.d/` | Makes CPU energy readings readable without root (for performance overlays) |
| `systemd-system/usb-wake.service` | `/etc/systemd/system/` | Fixed version of the USB wake unit |
| `systemd-system/ballin-symlink.*` | `/etc/systemd/system/` | Links the external "Ballin" drive to the path EmuDeck expects |
| `etc/plasmalogin.conf` | `/etc/` | Autologin into Plasma |
| `steam-autostart.desktop` | `~/.config/autostart/steam.desktop` | Starts Steam in Big Picture at login |
| [`../shared/steam-controller-layouts/`](../shared/steam-controller-layouts/)`<shortcut>/*.vdf` | `~/.local/share/Steam/steamapps/common/Steam Controller Configs/<account>/config/<shortcut>/` | Steam Input layouts for non Steam shortcuts, which Steam Cloud doesn't back up |
| [`../shared/antimicrox/xbox.gamecontroller.amgp`](../shared/antimicrox/) | `~/Documents/` | An older AntiMicroX profile, not used by anything now. Kept for reference |
| `emudeck/settings.sh` | `~/.config/EmuDeck/` | EmuDeck's choices (paths, emulators, options). Fill the RetroAchievements fields back in after restoring |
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
