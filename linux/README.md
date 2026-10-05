# Linux configs

Copies of everything hand made on the Linux (Bazzite) machine that no package or installer restores. Secrets are removed: the Steam ID in the controller layouts is zeroed, and the RetroAchievements login in the EmuDeck settings is blanked.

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
