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
| HTPC Suite tray app and installer | [`windows/install.ps1`](../windows/install.ps1), below |
| RetroArch wrapper for ES-DE | Not needed: RetroArch isn't a Flatpak on Windows |
| Tailscale, SSH, KDE Connect | All available for Windows. Hosting Remote Desktop needs Windows Pro |

## HTPC Suite on Windows

The same tray app and the same opt in parts run on Windows, through [`windows/install.ps1`](../windows/install.ps1). Run it from a **normal** PowerShell in the repo (it asks for administrator rights only for the parts that need them):

```
powershell -ExecutionPolicy Bypass -File .\windows\install.ps1                 # install or update, everything off
powershell -ExecutionPolicy Bypass -File .\windows\install.ps1 -List           # every part and whether it is on
powershell -ExecutionPolicy Bypass -File .\windows\install.ps1 -Enable dolphin,rom-links
powershell -ExecutionPolicy Bypass -File .\windows\install.ps1 -RomShare \\SERVER\ROMs
powershell -ExecutionPolicy Bypass -File .\windows\install.ps1 -Uninstall      # put back everything it changed
```

It installs Python 3.13 for your user with winget if there's no Python 3.11 or newer, puts PySide6 in its own environment under `%LOCALAPPDATA%\htpc-suite`, adds **HTPC Suite** to the Start menu and to startup (hidden in the tray), and adds `htpc-suite`, `htpc-rom-links` and `htpc-steam-games` commands to your PATH. Uninstall reverses every part it switched on, uninstalls programs it installed (but not ones you already had), and removes all of that.

| Part | On Windows |
|---|---|
| Programs: RetroArch, Dolphin, melonDS, Azahar, PCSX2, Cemu, Steam ROM Manager, Switchfin | winget packages `Libretro.RetroArch`, `DolphinEmulator.Dolphin`, `melonDS.melonDS`, `AzaharEmu.Azahar`, `PCSX2Team.PCSX2`, `Cemu.Cemu`, `SteamGridDB.RomManager`, `dragonflylee.switchfin` |
| Shared ROM folder | Saved login in Credential Manager plus a folder link to `\\SERVER\SHARE`. Needs Developer Mode. See [Shared ROM folder](shared-roms.md) |
| ROM library links | Scheduled task every 15 minutes. Needs Developer Mode for the links |
| Steam game shortcuts | Same manifest, with Windows launch lines that start each emulator directly. See [Steam game shortcuts](steam-games.md). RetroArch needs its cores downloaded once from its Online Updater |
| L3 + R3 quit | The helper below, switched on and off through a UAC prompt |
| Controller wake rule | `enable-controller-wake.ps1`, and `-Disable` to switch it off, through a UAC prompt |
| Steam Big Picture at login | Steam's own `Run` registry entry with `-bigpicture`. Switching off puts back what was there |
| YouTube TV kiosk | The Windows release, unpacked to `%LOCALAPPDATA%\Programs\youtube-tv-kiosk`. Needs Brave |

**Linux only, not offered on Windows:** autologin (it would mean storing the password in the registry, so use `netplwiz` below), USB wake and the CPU power rule (Linux kernel settings), ES-DE rules, the emulation drive link, EmuDeck couch fixes, the phone bottom screen (it relies on X11 tools), Steam ROM Manager parsers (they call EmuDeck's Linux launchers) and the emulator settings (captured from the Linux Flatpaks; Windows emulators keep their configs elsewhere).

**Tested how:** the shared Python core has unit tests that also load it as Windows (`python -m unittest discover -s shared/suite/tests`), and the PowerShell scripts parse cleanly in PowerShell 7. Nothing has run on a Windows machine yet, so treat the first run there as a test: the winget IDs are checked against the winget catalog, but where each emulator puts its executable, and Developer Mode links to a network share, still need confirming on real hardware.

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
| Switchfin | Windows zip from its GitHub releases |
| Kodi, ES-DE, EmuDeck, Prism Launcher, Steam | Official Windows installers |

Steam Input layouts in [`shared/steam-controller-layouts/`](../shared/steam-controller-layouts/) work on Windows too. Steam keeps them in `Steam\steamapps\common\Steam Controller Configs\<account>\config\<shortcut>\`.
