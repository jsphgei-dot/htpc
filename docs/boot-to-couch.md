# Boot to couch

The goal: from power off or suspend to a controller driven Big Picture screen, with no keyboard or mouse.

## Sequence

1. **Wake:** power button, or the PowerA Xbox Series X controller's Home button from suspend (see [Wake from suspend](#wake-from-suspend)).
2. **Login:** Plasma Login autologs into a Plasma (Wayland) session. Config: [`linux/etc/plasmalogin.conf`](../linux/etc/plasmalogin.conf), installed at `/etc/plasmalogin.conf`.
3. **Steam:** `~/.config/autostart/steam.desktop` launches Steam straight into Big Picture (`bazzite-steam steam://open/bigpicture`). Copy: [`linux/steam-autostart.desktop`](../linux/steam-autostart.desktop).
4. **Helpers start with the session:** `l3r3-quit` (user service) and, at boot, `usb-wake` (a system unit). See [Input](input.md) and [Apps](apps.md).

## OS

* **Bazzite stable**, KDE Plasma (Kinoite) variant. It's an image based OS: the system is replaced as a whole on update, and this machine adds **no layered packages**. Everything extra comes from Flatpak, Homebrew, AppImages or files in the home folder, so a fresh Bazzite install plus this repo rebuilds the stack.
* Command line tools come from Homebrew (`gh`, `node`, `tailscale`).

## Wake from suspend

The intended flow is to suspend from Big Picture, then wake the laptop with the controller's Home button. Every layer has to allow it:

1. **BIOS:** enable USB wake from S3 sleep. Without this, nothing on USB can wake the laptop, whatever Linux is set to.
2. **USB controllers:** must be allowed to wake the system (`/proc/acpi/wakeup`, entries `XHC0` and `XHC1`). `usb-wake.service` makes sure of this at boot. On this machine both are enabled by default anyway, so the service is a safety net.
3. **The device itself:** [`99-controller-wakeup.rules`](../linux/udev/99-controller-wakeup.rules) enables wake on the wired PowerA Xbox Series X controller. The same file also enables wake on the Bluetooth adapter, meant for the 8BitDo, but the 8BitDo can't wake the laptop, so that part does nothing. It's harmless and left in place.
4. **Kernel arguments:** `pcie_pme=nomsi` (wake reliability) and `bluetooth.disable_ertm=1` (Xbox Bluetooth controllers). See [configs](../linux/README.md#kernel-arguments).

The service as installed has bugs and shows as failed on every boot, though wake still works. A corrected version is in [`linux/systemd-system/usb-wake.service`](../linux/systemd-system/usb-wake.service). To install it:

```
sudo cp linux/systemd-system/usb-wake.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl restart usb-wake.service
```

Power settings: on AC, the laptop never suspends by itself and **closing the lid does nothing**, so it can run docked with the lid shut.

## Displays

The laptop is portable, so the display depends on where it's set up:

| Setup | Display | Mode |
|---|---|---|
| Living room (original) | TV over HDMI | **1368x768**, on purpose. The TV bleeds past its edges (overscan) at higher modes, even though 1920x1080 is offered. Don't "fix" this. |
| Desk | Acer XF270H monitor over HDMI | 1920x1080 at 144 Hz |

KDE remembers the mode per display, so moving between setups needs no changes.

## Set power state

The **Set power state** part (System group) sets the PC's power state by what it's doing, with one menu for each on its row in HTPC Suite:

| Menu | Used |
|---|---|
| While gaming | While a game HTPC Suite added to Steam runs, or Minecraft. Tick **Include Steam games** to count games from the Steam store and shortcuts you made yourself too. Without the tick they count as idle |
| While watching | While Switchfin or another app marked media runs |
| While idle | Whenever neither runs, such as in the Steam menus |
| All the time | Tick it to hold its own menu's state whatever runs. The other three menus are then greyed out |

Each menu offers **Don't change**, which leaves the PC's own state, and the states the PC has: the profiles of its power profile service on Linux (usually Power saver, Balanced and Performance), and its power plans on Windows, such as Balanced, Power saver and a vendor's High performance plan. A Windows PC with only Balanced (most laptops with modern standby) gets Windows 11's power modes instead: Best power efficiency, Balanced and Best performance. Out of the box, gaming saves power and the rest is left alone. Settings from before each activity had its own menu carry over.

The tray app checks what Steam is running every 2 seconds ([`power_saving.py`](../shared/suite/power_saving.py)): the `RunningAppID` registry value on Windows, and the `AppId=` of Steam's `reaper` launcher on Linux. Which suite shortcut counts as what comes from the [Steam games manifest](steam-games.md): every `[[game]]` is a game, and an `[[app]]` counts by its `kind` (`media` or `game`). A media app running at the same time as a game counts as watching. Nothing started outside Steam counts, and nothing changes while the tray app is closed.

**Choose apps** on the row lists every shortcut in your Steam accounts and every installed Steam store app (the suite's own game shortcuts are left out, since they are always games). Each can stay at Default or be marked Game, Media or Neither, for example a Plex or Jellyfin app you added to Steam yourself as Media, or a store game you don't want to count as Neither. Marks are kept by Steam app ID in `~/.config/htpc-suite/power-saving.json` (`apps`), with the All the time tick, each menu's state and the Include Steam games tick, and they win over the manifest's `kind`.

* **Linux:** switches profiles through the power profile service on D-Bus, which `power-profiles-daemon` and TuneD's `tuned-ppd` (Bazzite, Fedora) both provide. The part can't be turned on without one.
* **Windows:** switches the active power plan with `powercfg`, or on a PC with only Balanced, Windows 11's power mode on top of it.

Moving between two states keeps the PC's own state from before the first. When a menu says Don't change, and when the part is turned off or the tray app closes, that state comes back, unless the state was changed by hand in the meantime, in which case your choice stays. If the PC was already in the state chosen, nothing is put back. What was changed is kept in `power-saving-state.json` in the suite's data folder, so a crash or restart still puts it back.

## Audio

Audio goes to the HDMI output (the connected display's speakers or receiver), set as the default in PipeWire. Bluetooth headphones are paired for quiet listening.

## Updates

Bazzite's updater (`uupd`) runs automatically: it downloads the new system image, then Flatpaks and Homebrew. **A system update only applies on the next clean reboot.** Lessons from Sep 2026:

* A hard power off (holding the power button) after an update was downloaded **discards it**, and the next boot stays on the old version.
* Afterwards the updater can wrongly report that no update is available, while still printing "Updates Completed Successfully" (which only covered Flatpak and Homebrew).
* Check what's running with `rpm-ostree status`. If you're stuck, `sudo rpm-ostree cleanup -p` then `sudo bootc upgrade` and a clean reboot sorted it.
