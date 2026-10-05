# Input

Everything is meant to work from a controller. A phone covers the rare cases that need typing or a pointer.

## Controllers

* **Xbox style controller (PowerA, wired):** the main couch controller, and **the only one that can wake the laptop**. Its Home button wakes it from suspend (see [Wake from suspend](boot-to-couch.md#wake-from-suspend)).
* **8BitDo Ultimate / Pro 2:** also used, wired or wireless. It can't wake the laptop, so wake with the PowerA controller or the power button first.

## Steam Input vs AntiMicroX

**Steam Input** handles controllers for Big Picture, Steam games and most shortcuts.

The exception is anything that needs **keyboard emulation**. Steam Input fakes keyboard presses through XTest, which KWin restricts on Wayland, so they silently do nothing. The YouTube TV kiosk is navigated with arrow keys, Enter and Escape, so it uses **AntiMicroX** instead (Flatpak `io.github.antimicrox.antimicrox`). AntiMicroX creates a real virtual input device that Wayland treats as hardware. For those shortcuts:

1. Set Steam Input to **Forced Off** in the shortcut's controller settings, so the raw controller passes through.
2. The launch script starts AntiMicroX with its profile and stops it on exit (the kiosk repo has the profile).

## L3 + R3 quits the focused app

`l3r3-quit` closes whatever window is focused when you press both sticks in, the same as Alt+F4. It's the universal way out of an app with no controller exit, and the only way to dismiss an unexpected popup (a dialog, an updater, a crash window) that grabs focus and can't be driven with a controller. **It must stay always on and instant.** Never pause it or add a delay, even to suit another app.

* Script: [`linux/bin/l3r3-quit.py`](../linux/bin/l3r3-quit.py), installed at `~/.local/bin/l3r3-quit.py`
* User service: [`linux/systemd-user/l3r3-quit.service`](../linux/systemd-user/l3r3-quit.service), installed at `~/.config/systemd/user/`, enabled for the graphical session
* On Windows, the same job is done by `l3r3-quit.exe`. See [Windows](windows.md#l3--r3-quit-helper).
* It listens to every gamepad without grabbing it, so games still get all input, and it picks up newly connected controllers within 5 seconds.
* It fires the moment both sticks are down, with no hold delay, by design. In the YouTube kiosk this means L3 + R3 closes it instantly instead of showing the kiosk's own exit menu; see [Known issues](known-issues.md#l3--r3-closes-the-youtube-kiosk-instantly-without-its-exit-menu).

## Phone as a remote

* **KDE Connect** (built in): remote mouse and keyboard from the phone. If remote input stops working, check `journalctl --user -b | grep kdeconnect` for "RemoteDesktop portal not authenticated". See [Known issues](known-issues.md#kde-connect-remote-input-refused).
* **HeliBoard** (phone keyboard): its D-pad layout can be edited to add Escape (key code `-10017`) and Tab (`-10014`). Settings, then Secondary layouts, then D-pad.
