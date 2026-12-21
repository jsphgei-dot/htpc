# Boot to couch

The goal: from power off or suspend to a controller driven Big Picture screen, with no keyboard or mouse.

## Sequence

1. **Wake:** power button, or a wired controller's Home button from suspend (see [Wake from suspend](#wake-from-suspend)).
2. **Login:** Plasma Login autologs into a Plasma (Wayland) session. Config: [`linux/etc/plasmalogin.conf`](../linux/etc/plasmalogin.conf), installed at `/etc/plasmalogin.conf`. On Windows, **Automatic sign in** sets up Windows' own automatic sign in, see [Windows](windows.md#automatic-sign-in).
3. **Steam:** `~/.config/autostart/steam.desktop` launches Steam straight into Big Picture (`bazzite-steam steam://open/bigpicture`). Copy: [`linux/steam-autostart.desktop`](../linux/steam-autostart.desktop).
4. **Helpers start with the session:** `l3r3-quit` (user service) and, at boot, `usb-wake` (a system unit). See [Input](input.md) and [Apps](apps.md).

## OS

* **Bazzite**, KDE Plasma variant, is the main target. It's an image based OS: the system is replaced as a whole on update, and the suite adds **no layered packages**. Everything extra comes from Flatpak, Homebrew or the suite's own folders. Tailscale comes from Homebrew.
* Plain Fedora with KDE Plasma and Linux Mint 22 with Cinnamon work too. See the [requirements](../README.md#requirements).

## Wake from suspend

The intended flow is to suspend from Big Picture, then wake the PC with the controller's Home button. Every layer has to allow it:

1. **BIOS:** enable USB wake from S3 sleep. Without this, nothing on USB can wake the PC, whatever Linux is set to.
2. **USB controllers:** must be allowed to wake the system (`/proc/acpi/wakeup`, entries `XHC0` and `XHC1`). The **USB wake** part installs `usb-wake.service`, which makes sure of this at boot.
3. **The device itself:** [`99-controller-wakeup.rules`](../linux/udev/99-controller-wakeup.rules) enables wake on one wired controller (USB id `20d6:2009`) and one Bluetooth adapter (`04ca:3016`). For another controller, check that `lsusb -v -d <id>` shows the Remote Wakeup bit and add a line with its id. Most wireless controllers can't wake a PC.
4. **Kernel arguments:** `pcie_pme=nomsi` (wake reliability) and `bluetooth.disable_ertm=1` (Xbox Bluetooth controllers). See [configs](../linux/README.md#kernel-arguments).

## Set power state

The **Set power state** part (System group) sets the PC's power state by what it's doing, with one menu for each on its row in HTPC Suite:

| Menu | Used |
|---|---|
| While gaming | While a game HTPC Suite added to Steam runs, or an app marked game. Tick **Include Steam games** to count games from the Steam store and shortcuts you made yourself too. Without the tick they count as idle |
| While watching | While Switchfin or another app marked media runs |
| While idle | Whenever neither runs, such as in the Steam menus |
| All the time | Tick it to hold its own menu's state whatever runs. The other three menus are then greyed out |

Each menu offers **Don't change**, which leaves the PC's own state, and the states the PC has: the profiles of its power profile service on Linux (usually Power saver, Balanced and Performance), and its power plans on Windows, such as Balanced, Power saver and a vendor's High performance plan. A Windows PC with only Balanced (most laptops with modern standby) gets Windows 11's power modes instead: Best power efficiency, Balanced and Best performance. Out of the box, gaming saves power and the rest is left alone. Settings from before each activity had its own menu carry over.

The tray app checks what Steam is running every 2 seconds ([`power_saving.py`](../shared/suite/power_saving.py)): the `RunningAppID` registry value on Windows, and the `AppId=` of Steam's `reaper` launcher on Linux. Which suite shortcut counts as what comes from the [Steam games manifest](steam-games.md): every `[[game]]` is a game, and an `[[app]]` counts by its `kind` (`media` or `game`). A media app running at the same time as a game counts as watching. Nothing started outside Steam counts, and nothing changes while the tray app is closed.

**Choose apps** on the row lists every shortcut in your Steam accounts and every installed Steam store app (the suite's own game shortcuts are left out, since they are always games). Each can stay at Default or be marked Game, Media or Neither, for example a Plex or Jellyfin app you added to Steam yourself as Media, or a store game you don't want to count as Neither. Marks are kept by Steam app ID in `~/.config/htpc-suite/power-saving.json` (`apps`), with the All the time tick, each menu's state and the Include Steam games tick, and they win over the manifest's `kind`.

* **Linux:** switches profiles through the power profile service on D-Bus, which `power-profiles-daemon` and TuneD's `tuned-ppd` (Bazzite, Fedora) both provide. The part can't be turned on without one.
* **Windows:** switches the active power plan with `powercfg`, or on a PC with only Balanced, Windows 11's power mode on top of it.

Moving between two states keeps the PC's own state from before the first. When a menu says Don't change, and when the part is turned off or the tray app closes, that state comes back, unless the state was changed by hand in the meantime, in which case your choice stays. If the PC was already in the state chosen, nothing is put back. What was changed is kept in `power-saving-state.json` in the suite's data folder, so a crash or restart still puts it back.
