# Known issues and lessons

## Open

### L3 + R3 closes the YouTube kiosk without its exit menu

The kiosk opens an "Exit YouTube?" menu when L3 + R3 is held for a second. `l3r3-quit` closes the focused window the instant both sticks are pressed, so on this machine it should close Brave before that menu appears. (Found by reading both pieces of code, not yet confirmed with a controller.)

`l3r3-quit` itself must not change: it has to stay always on and instant, because it's the only way to dismiss an unexpected popup from the couch, and a popup can appear over any app, the kiosk included. So the fix belongs on the kiosk's side: give its exit menu a combo that doesn't use L3 + R3.

### `usb-wake.service` fails on every boot

Harmless, since wake works, but the unit shows as failed. Details and the fixed version are in [Boot to couch](boot-to-couch.md#wake-from-suspend).

### Leftover `~/.local/bin/kdeconnectd`

A capability free copy of the KDE Connect daemon, from the workaround below. No longer needed since Bazzite 44.20260929, and safe to delete.

## Lessons

### Hard power offs lose pending updates

If the screen freezes, try switching to a text console (Ctrl+Alt+F3) or SSH in before holding the power button. A hard power off throws away any downloaded update. See [Updates](boot-to-couch.md#updates).

### KDE Connect remote input refused

In Bazzite builds up to 44.20260921, `/usr/bin/kdeconnectd` carried the `cap_net_admin` file capability. That made the kernel hide its process details, so the desktop's remote control portal couldn't identify it and refused every request ("Unable to open /proc/PID/root"). No permission prompt ever appeared, because the request was refused before the prompt step. Fixed in 44.20260929. Check with `getcap /usr/bin/kdeconnectd`, which should print nothing.

### YouTube TV kiosk

* **Keep the spoofed device identity stable.** Switching the TV user agent back and forth on one Google account in a short time got TV playback throttled account wide.
* **Never attach a debug port or devtools** to the kiosk browser. It can get the client refused by YouTube. The kiosk logs diagnostics to localStorage instead (key `ytkiosk-adlog`).
* **Don't `flatpak kill` shared apps** while testing. Stopping an app by Flatpak ID once killed the live kiosk; stop only the process you started.

### Display resolution on the living room TV

1368x768 looks like a mistake but isn't. See [Displays](boot-to-couch.md#displays).
