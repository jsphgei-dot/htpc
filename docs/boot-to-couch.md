# Boot to couch

The goal: from power off or suspend to a controller driven Big Picture screen, with no keyboard or mouse.

## Sequence

1. **Wake:** power button, or the PowerA Xbox style controller's Home button from suspend (see [Wake from suspend](#wake-from-suspend)).
2. **Login:** Plasma Login autologs into a Plasma (Wayland) session. Config: [`configs/etc/plasmalogin.conf`](../configs/etc/plasmalogin.conf), installed at `/etc/plasmalogin.conf`.
3. **Steam:** `~/.config/autostart/steam.desktop` launches Steam straight into Big Picture (`bazzite-steam steam://open/bigpicture`). Copy: [`configs/steam-autostart.desktop`](../configs/steam-autostart.desktop).
4. **Helpers start with the session:** `l3r3-quit` (user service) and, at boot, `usb-wake` and `ballin-symlink` (system units). See [Input](input.md) and [Apps](apps.md).

## OS

* **Bazzite stable**, KDE Plasma (Kinoite) variant. It's an image based OS: the system is replaced as a whole on update, and this machine adds **no layered packages**. Everything extra comes from Flatpak, Homebrew, AppImages or files in the home folder, so a fresh Bazzite install plus this repo rebuilds the stack.
* Command line tools come from Homebrew (`gh`, `node`, `tailscale`).

## Wake from suspend

The intended flow is to suspend from Big Picture, then wake the laptop with the controller's Home button. Every layer has to allow it:

1. **BIOS:** enable USB wake from S3 sleep. Without this, nothing on USB can wake the laptop, whatever Linux is set to.
2. **USB controllers:** must be allowed to wake the system (`/proc/acpi/wakeup`, entries `XHC0` and `XHC1`). `usb-wake.service` makes sure of this at boot. On this machine both are enabled by default anyway, so the service is a safety net.
3. **The device itself:** [`99-controller-wakeup.rules`](../configs/udev/99-controller-wakeup.rules) enables wake on the PowerA wired controller. The same file also enables wake on the Bluetooth adapter, meant for the 8BitDo, but the 8BitDo can't wake the laptop, so that part does nothing. It's harmless and left in place.
4. **Kernel arguments:** `pcie_pme=nomsi` (wake reliability) and `bluetooth.disable_ertm=1` (Xbox Bluetooth controllers). See [configs](../configs/README.md#kernel-arguments).

The service as installed has bugs and shows as failed on every boot, though wake still works. A corrected version is in [`configs/systemd-system/usb-wake.service`](../configs/systemd-system/usb-wake.service). To install it:

```
sudo cp configs/systemd-system/usb-wake.service /etc/systemd/system/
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

## Audio

Audio goes to the HDMI output (the connected display's speakers or receiver), set as the default in PipeWire. Bluetooth headphones are paired for quiet listening.

## Updates

Bazzite's updater (`uupd`) runs automatically: it downloads the new system image, then Flatpaks and Homebrew. **A system update only applies on the next clean reboot.** Lessons from Sep 2026:

* A hard power off (holding the power button) after an update was downloaded **discards it**, and the next boot stays on the old version.
* Afterwards the updater can wrongly report that no update is available, while still printing "Updates Completed Successfully" (which only covered Flatpak and Homebrew).
* Check what's running with `rpm-ostree status`. If you're stuck, `sudo rpm-ostree cleanup -p` then `sudo bootc upgrade` and a clean reboot sorted it.
