# Windows

The same couch setup on Windows 10 or 11: boot into Big Picture, drive everything with a controller, and keep L3 + R3 as the way out of anything. Most of the stack carries over; the main difference is that Windows needs its own L3 + R3 helper.

| Linux piece | On Windows |
|---|---|
| `l3r3-quit` (Python, systemd) | **`l3r3-quit.exe`** in [`windows/`](../windows/), run by a logon task |
| Autologin + Steam autostart | Windows autologin + Steam's own startup settings (below) |
| Wake: BIOS + `usb-wake` + udev rule + kernel args | BIOS + [`enable-controller-wake.ps1`](../windows/enable-controller-wake.ps1) |
| AntiMicroX for the kiosk | Not needed: Steam Input keyboard emulation works on Windows |
| Decky Loader (EmuDecky) | **Not available.** Decky is Linux only |
| Ballin drive symlink | Not needed: give the drive a fixed letter in Disk Management |
| RetroArch wrapper for ES-DE | Not needed: RetroArch isn't a Flatpak on Windows |
| Tailscale, SSH, KDE Connect | All available for Windows. Hosting Remote Desktop needs Windows Pro |

## L3 + R3 quit helper

`l3r3-quit.exe` works the same as on Linux: the moment both sticks are pressed on any controller, it closes the focused window, the same as Alt+F4.

* **Every layout:** Xbox style controllers (including PowerA, and the 8BitDo in X mode) are read through XInput. Nintendo and PlayStation layouts (including the 8BitDo in Switch mode) are read as HID devices, where L3 and R3 are buttons 11 and 12 by convention.
* **Never in the way:** it only listens in the background, so games still get every input. It skips the desktop and taskbar, where Alt+F4 would open the Shut Down dialog instead.
* **Runs elevated,** through a scheduled task at logon. Windows won't let a normal program close an elevated window, and the popups this exists for (installers, updaters, admin prompts) often are elevated. The one thing it can't close is the UAC prompt itself, which runs on a separate secure screen.
* **One close per press:** a controller can appear twice (the controller plus Steam Input's virtual copy), so after each close it ignores further presses for half a second.

Install, from an elevated PowerShell in the repo's `windows` folder:

```
powershell -ExecutionPolicy Bypass -File .\install-l3r3-quit.ps1
```

It builds the exe with the C# compiler that ships with Windows (no SDK needed), installs it to `%LOCALAPPDATA%\Programs\l3r3-quit`, and starts it. Remove it with `-Uninstall`. Every close is logged to `%LOCALAPPDATA%\l3r3-quit\l3r3-quit.log`, together with each controller it detects. Check there first if a controller doesn't respond.

**Not yet tested on Windows hardware.** It compiles cleanly, and the combo logic has tests (`dotnet run --project windows/l3r3-quit/tests`). The controller reading and window closing need a first run on a real machine. The button 11 and 12 convention in particular is worth confirming for each non Xbox controller (the log shows which controllers it saw).

## Boot to couch

1. **Autologin:** run `netplwiz`, select the account, and untick "Users must enter a user name and password". If the box is missing, turn off Windows Hello sign in for Microsoft accounts first (Settings, Accounts, Sign in options). Autologin means anyone with physical access gets in, so only do this on a machine that stays at home.
2. **Steam:** in Steam's settings, turn on "Run Steam when my computer starts", and under Interface turn on "Start Steam in Big Picture Mode".
3. **L3 + R3 helper:** installed as above; it starts at every logon.

## Wake from suspend

1. Enable USB wake from sleep in the BIOS.
2. Plug in the controller, then run from an elevated PowerShell:
   ```
   powershell -ExecutionPolicy Bypass -File .\enable-controller-wake.ps1
   ```
   It arms every wake capable device whose name looks like a controller, and lists everything allowed to wake the PC. Pass `-Match "<name pattern>"` to pick devices by name.

As on Linux, it depends on the controller: wired Xbox style controllers usually can wake the PC, and the 8BitDo can't.

## Apps

| App | Windows |
|---|---|
| YouTube TV kiosk | The [`youtube-tv-kiosk`](https://github.com/jsphgei-dot/youtube-tv-kiosk) Windows release |
| DeckTube | `DeckTube-Setup.exe` from its GitHub releases |
| Switchfin | Windows zip from its GitHub releases |
| Kodi, ES-DE, EmuDeck, Steam | Official Windows installers |

Steam Input layouts in [`shared/steam-controller-layouts/`](../shared/steam-controller-layouts/) work on Windows too. Steam keeps them in `Steam\steamapps\common\Steam Controller Configs\<account>\config\<shortcut>\`.
