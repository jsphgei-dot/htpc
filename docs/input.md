# Input

Everything is meant to work from a controller. A phone covers the rare cases that need typing or a pointer.

## Controllers

* **PowerA Xbox Series X controller (wired):** the main couch controller, and **the only one that can wake the laptop**. Its Home button wakes it from suspend (see [Wake from suspend](boot-to-couch.md#wake-from-suspend)).
* **8BitDo Ultimate / Pro 2:** also used, wired or wireless. It can't wake the laptop, so wake with the PowerA controller or the power button first.

## Steam Input vs AntiMicroX

**Steam Input** handles controllers for Big Picture, Steam games and most shortcuts.

The exception is anything that needs **keyboard emulation**. Steam Input fakes keyboard presses through XTest, which KWin restricts on Wayland, so they silently do nothing. The YouTube TV kiosk is navigated with arrow keys, Enter and Escape, so it uses **AntiMicroX** instead (Flatpak `io.github.antimicrox.antimicrox`). AntiMicroX creates a real virtual input device that Wayland treats as hardware. For those shortcuts:

1. Set Steam Input to **Forced Off** in the shortcut's controller settings, so the raw controller passes through.
2. The launch script starts AntiMicroX with its profile and stops it on exit (the kiosk repo has the profile).

Every connected controller drives the kiosk, not just the first. AntiMicroX only gives its profile to the pads connected when it starts, so the launch script watches for new pads. A pad switched on after the kiosk opens works about 4 seconds later: on Windows the script sends the profile to AntiMicroX again, and on Linux it restarts AntiMicroX.

## L3 + R3 closes the focused app

`l3r3-quit` closes whatever window is focused when you press both sticks in, the same as Alt+F4. It's the universal way out of an app with no controller exit, and the only way to dismiss an unexpected popup (a dialog, an updater, a crash window) that grabs focus and can't be driven with a controller. **It must stay always on and instant.** Never pause it or add a delay, even to suit another app.

* Script: [`linux/bin/l3r3-quit.py`](../linux/bin/l3r3-quit.py), installed at `~/.local/bin/l3r3-quit.py`
* User service: [`linux/systemd-user/l3r3-quit.service`](../linux/systemd-user/l3r3-quit.service), installed at `~/.config/systemd/user/`, enabled for the graphical session
* On Windows, the same job is done by `l3r3-quit.exe`. See [Windows](windows.md#l3--r3-quit-helper).
* It listens to every gamepad without grabbing it, so games still get all input, and it picks up newly connected controllers within 5 seconds.
* It fires the moment both sticks are down, with no hold delay, by design. In the YouTube kiosk this means L3 + R3 closes it instantly instead of showing the kiosk's own exit menu; see [Known issues](known-issues.md#l3--r3-closes-the-youtube-kiosk-instantly-without-its-exit-menu).

## Phone as a remote

For the moments a controller can't cover (typing a search, a stray dialog, a mouse only app), the phone becomes a full remote. Two pieces work together:

* **KDE Connect** (built into Plasma, app on the phone): remote mouse and keyboard. It sends whatever the phone's keyboard types to the laptop.
* **HeliBoard** ([HeliBorg/HeliBoard](https://github.com/HeliBorg/HeliBoard)), an open source Android keyboard, used as the phone keyboard inside KDE Connect, with a **custom D-pad layout**. Phone keyboards normally have no Escape key, and Escape is "back" in the YouTube kiosk and most couch apps. The custom layout adds **Esc** and **Tab** keys next to HeliBoard's arrow keys, which completes remote control: arrows to move, Enter to select, Esc to go back, Tab to jump between fields.

The layout is in [`shared/heliboard/dpad.json`](../shared/heliboard/dpad.json). It's HeliBoard's stock D-pad layout with two keys added to the middle row: `esc` (key code `-10017`) and `tab` (`-10014`). To install it on the phone:

1. In HeliBoard's settings, open **Secondary layouts**, then **D-pad**.
2. Replace the layout with the contents of `dpad.json` and save.
3. Open the D-pad with HeliBoard's **D-pad key** (turn it on in settings if it isn't showing), or set a space bar swipe to toggle the D-pad.

If remote input from the phone stops working, check `journalctl --user -b | grep kdeconnect` for "RemoteDesktop portal not authenticated". See [Known issues](known-issues.md#kde-connect-remote-input-refused). On Windows, KDE Connect has its own Windows build, and HeliBoard works the same since it runs on the phone.

## Phone as the DS, 3DS and GamePad bottom screen

DS, 3DS and Wii U games need a second, touchable screen, and the phone becomes that screen. Switch on **Phone bottom screen** and **EmuDeck couch fixes** in the suite, and the first time it creates the `vnc-box` distrobox (x11vnc and adb) and asks for the VNC password (`linux/install.sh --vnc-box` does the same from a terminal). To change the password later, use the **Change password** button beside the checkbox (VNC reads only the first 8 characters). The **Use the phone** switch in the HTPC Suite panel in Big Picture turns the phone screen on or off for the next game, like `ds-bottom-screen on` and `off`.

When an EmuDeck launcher starts melonDS, Azahar or Cemu:

1. [`ds-bottom-screen`](../linux/bin/ds-bottom-screen) `prep` gives the bottom screen a screen of its own at 1920,0. With the TV connected and the lid open, that's the laptop panel at 1024x768 beside the TV, or at full resolution when **Lower laptop screen to 1024x768** is cleared on the Phone bottom screen row in HTPC Suite. With no separate screen (no TV, lid closed, or no panel), it's a 1024x768 virtual screen from Plasma's `krfb-virtualmonitor`. Then it switches the emulator to a separate bottom screen window (melonDS window 1, Cemu's GamePad view, and for Azahar a bottom screen only second window while the TV keeps its layout, or the separate windows layout when the patched Azahar from [Apps](apps.md) is not installed). On the laptop panel the TV shows the top screen alone, since the bottom screen is right beside it. On a virtual screen nobody can see it, so the TV keeps the hybrid layout (melonDS and the patched Azahar) and the bottom screen stays on the TV as well as the phone.
2. `ds-phone-vnc.service` runs [`ds-phone-vnc`](../linux/bin/ds-phone-vnc), which finds that window, makes it fullscreen on the bottom screen and shares only it with x11vnc from the distrobox (without melonDS's menu bar).
3. The phone's VNC app connects to port **5902**. Over USB with debugging allowed, [`ds-phone-adb`](../linux/bin/ds-phone-adb) forwards the phone's own `127.0.0.1:5902` to the laptop, so a cable works too.
4. On exit, `restore` puts the normal layouts back, stops the share, removes the virtual screen, puts the laptop panel back at full resolution and turns it off again while the TV is still connected.

**Why x11vnc and not the virtual screen's own VNC server.** `krfb-virtualmonitor` is a VNC server too, but on Wayland its input goes through the remote desktop portal, which asks for permission on screen. So it only provides the screen: it gets a random password on port 5904 that nobody uses, and the phone keeps using x11vnc, the tap relay and the USB forward on 5902 as before. Games on the virtual screen still run at full speed with nothing watching it.

**The 50 ms touch extension.** Port 5902, where the phone expects the VNC server, is really [`ds-phone-tap-relay`](../linux/bin/ds-phone-tap-relay), which passes everything through to x11vnc on 5903. A phone tap arrives as a press and a release a few milliseconds apart, faster than the emulated touch screen is polled, so many taps never register. The relay holds every press down, and every release up, for at least 50 ms, so each tap spans a few frames. All other VNC traffic is untouched.

**Where the windows go.** Switch on **Emulator window rules** too. It merges KWin rules from [`linux/kwin/htpc-window-rules.kwinrules`](../linux/kwin/htpc-window-rules.kwinrules) into `~/.config/kwinrulesrc` (other rules are kept, and switching it off takes out only these): melonDS fullscreen, the melonDS and Azahar bottom screens fullscreen at 1920,0 (the panel or the virtual screen), and for Cemu the game fullscreen on the TV and the GamePad view fullscreen there too. The GamePad view can't take focus, so L3 + R3 closes the game rather than just the GamePad window. Without these rules Cemu opened both of its windows on the laptop panel.

`ds-bottom-screen off` (and `on`) is the master switch. While it's off, the games keep their normal single screen layout. `ds-bottom-screen status` shows which bottom screen the next game will use.
