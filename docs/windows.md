# Windows

The same couch setup on Windows 10 or 11: boot into Big Picture, drive everything with a controller, and keep L3 + R3 as the way out of anything. Most of the stack carries over; the main difference is that Windows needs its own L3 + R3 helper.

| Linux piece | On Windows |
|---|---|
| `l3r3-quit` (Python, systemd) | **`l3r3-quit.exe`** in [`windows/`](../windows/), run by a logon task |
| Autologin + Steam autostart | **Automatic sign in** (below) + Steam's own startup settings |
| Wake: BIOS + `usb-wake` + udev rule + kernel args | BIOS + [`enable-controller-wake.ps1`](../windows/enable-controller-wake.ps1) |
| HTPC Suite tray app and installer | [`windows/install.ps1`](../windows/install.ps1), below |
| Tailscale | Available for Windows |

## HTPC Suite on Windows

The same tray app and the same opt in parts run on Windows, through [`windows/install.ps1`](../windows/install.ps1). **Without a copy of the repo**, open `htpc-suite-setup.exe` from the setup guide, built from [`installer.iss`](../windows/installer.iss), which runs `setup.ps1` for you and lists HTPC Suite in Settings under Apps, where uninstalling runs `install.ps1 -Uninstall`. Or download [`setup.ps1`](../windows/setup.ps1) and run `powershell -ExecutionPolicy Bypass -File setup.ps1` from a normal PowerShell. It downloads the channel's signed build into `%LOCALAPPDATA%\htpc-suite\source`, checks its signature with Windows' own `ssh-keygen`, then runs that copy's `install.ps1`. Updates replace that folder with the next build. No Git or GitHub account is needed, and `install.ps1` options pass through.

From a copy of the repo, run `install.ps1` from a **normal** PowerShell in the repo (it asks for administrator rights only for the parts that need them):

```
powershell -ExecutionPolicy Bypass -File .\windows\install.ps1                 # install or update, everything off
powershell -ExecutionPolicy Bypass -File .\windows\install.ps1 -List           # every part and whether it is on
powershell -ExecutionPolicy Bypass -File .\windows\install.ps1 -Enable dolphin,rom-links
powershell -ExecutionPolicy Bypass -File .\windows\install.ps1 -RomShare \\SERVER\ROMs
powershell -ExecutionPolicy Bypass -File .\windows\install.ps1 -NoUpdate       # install or update but leave out of date parts alone
powershell -ExecutionPolicy Bypass -File .\windows\install.ps1 -Uninstall      # put back everything it changed
```

**A setup profile skips the typing.** Put the parts to turn on and their details in `%USERPROFILE%\.config\htpc-suite\provision.toml`, and the share password and SteamGridDB key in `credentials.toml` beside it. A first install with no part options turns those parts on by itself, and `htpc-suite --provision` does the same later. The suite refuses a credentials file that Everyone or the PC's Users group can read. `shared/provision.example.toml` shows the format. `htpc-suite --save-profile` writes both files from the setup this PC has now. Add the share password to `credentials.toml` yourself, since the saved one is only for Windows to read.

**Updates:** every run also updates the parts that are on but out of date. That covers programs winget has a newer version of (including ones you installed before the suite), the pinned packages in the suite's own Python (`shared/requirements.txt`, PySide6 Essentials with checked hashes; the tray app stops for a moment only when they change), the L3 + R3 helper when its source changed (through a UAC prompt), and the editable configs you haven't changed (ones you edited are kept as they are). A broken or too old suite Python environment is made again. Afterwards, if Steam game shortcuts are on and an update moved a program, the shortcuts are pointed at its new place under the same appids, so art and play time stay. That closes Steam for a moment. `htpc-suite --list` marks parts with an update, `htpc-suite --update [KEYS]` runs the same updates by hand, the tray app shows an Update button for them, and `htpc-steam-games stale` lists shortcuts that need pointing again.

**Update notifications:** the tray app checks two minutes after login and every six hours for a newer HTPC Suite, newer add-ons and winget updates for the parts that are on. It sends one notification and swaps the controller icon for a green update arrow. Big Picture hides Windows notifications, so the same news also shows as a banner over Steam the next time Steam is in front with no game running; it never takes the controller and goes after 30 seconds or a click. To install from the couch, open **HTPC Settings** in the Steam library (Steam game shortcuts adds it) and select **Update now** on its Updates page: it checks for updates, asks before it changes programs that were installed before HTPC Suite, then runs the update full screen and closes when done. On the desktop, right click the tray icon and select **Update now**, or select it in the suite window, to check for updates and install everything silently, the same as `htpc-suite --update-all`. The suite reinstall runs `install.ps1 -NoUpdate -FromTray` hidden, restarts the tray app and reports how it went. A program that is open when it updates is closed first, since Windows can't replace a running program, and started again afterwards, through Steam if Steam started it. An unsaved game is lost. A program whose own installer asks for administrator rights can still show a UAC prompt.

It installs Python 3.13 for your user with winget if there's no Python 3.11 or newer, puts the pinned packages from `shared\requirements.txt` (PySide6 Essentials) in its own environment under `%LOCALAPPDATA%\htpc-suite`, adds **HTPC Suite** to the Start menu and to startup (hidden in the tray), and adds `htpc-suite`, `htpc-rom-links` and `htpc-steam-games` commands to your PATH. Uninstall reverses every part it switched on, uninstalls programs it installed (but not ones you already had), and removes all of that.

| Part | On Windows |
|---|---|
| Programs: RetroArch, melonDS, Azahar, PCSX2, Cemu | The suite's own portable copies, each in `%LOCALAPPDATA%\htpc-suite\programs\<part>` with its data in `htpc-suite\program-data\<part>`, so none of them shares settings or saves with a copy you install yourself. melonDS, PCSX2 and Cemu come from their GitHub releases, Azahar from the suite's patched build (`azahar-htpc`, the release named in `shared/suite/release-pins`, kept only when the suite's key signed it), RetroArch's stable build from libretro's buildbot. Portable mode: melonDS and Cemu keep their data in a `portable` folder and Azahar in a `user` folder next to the exe, each linked to the data folder. PCSX2 gets a `portable.txt` naming its `data` folder. RetroArch keeps its own `retroarch.cfg` next to the exe (carried over on updates, and always present so it never reads one from `%APPDATA%`) and links its `saves`, `states`, `system`, `cores`, `config`, `playlists`, `thumbnails`, `remaps`, `screenshots` and `downloads` folders to the data folder. The first install copies the data the shared copy had, never its program files. A winget copy an older suite installed is uninstalled once the suite's copy is in place, and one you had before the suite is never touched. Each has a Start menu entry named "<Program> (HTPC Suite)" |
| Program: Switchfin | The suite's own copy in `htpc-suite\programs\switchfin`, from its GitHub releases. Switchfin has no portable mode, so its settings and Jellyfin login stay in `%LOCALAPPDATA%\Switchfin`, which a Switchfin you install yourself shares. The suite window says so |
| Program: Dolphin | The latest release from dolphin-emu.org, since winget only has Dolphin 5.0 from 2016 and its download now answers 403. The suite's own portable copy lives in `%LOCALAPPDATA%\htpc-suite\programs\dolphin`, with its settings and saves in `htpc-suite\program-data\dolphin` (the `User` folder next to `Dolphin.exe` links there), so it never shares anything with a Dolphin you run yourself. Updates replace the program folder and keep the data. The first time, it copies the saves, Wii system files and cheats from the Dolphin you already have, but not its settings, and an older suite's copy in `%LOCALAPPDATA%\Programs\Dolphin-x64` moves on the next update. The Start menu entry is "Dolphin (HTPC Suite)" |
| Shared ROM folder | Saved login in Credential Manager plus a folder link to `\\SERVER\SHARE`. Needs Developer Mode. See [Shared ROM folder](shared-roms.md) |
| ROM library links | Scheduled task every 15 minutes. Needs Developer Mode for the links |
| Game streaming cache | [`rom_stream.py`](../shared/suite/rom_stream.py) mounts the share's mirror at `~\Emulation\roms-stream` through WinFsp's FUSE layer, as it does through FUSE on Linux. The Run key **HTPC game streaming** starts it at sign in. It runs the mount in a child process and starts that again whenever it ends, as systemd does on Linux, and writes `rom-stream.pid` so turning it off ends only it. WinFsp comes from its pinned MSI through the elevated helper, which checks the checksum and the signer (Navimatics LLC) again before `msiexec /qn`, and `winfsp-installed-by-suite` notes that turning it off should remove it. **Keep games on this PC** came before it: turning the cache on moves those whole copies from `~\Emulation\roms-kept` into the cache as finished games (the cache checks them against the share when it starts), and until then the ROM links keep pointing at them. |
| Steam game shortcuts | Same manifest, with Windows launch lines. Each game starts through the suite's `play.py` (below) with Steam Input set to Enabled, or Forced Off when its launch options run AntiMicroX. See [Steam game shortcuts](steam-games.md) |
| Emulator settings | Changes only the settings below, remembers what each was, and puts them back when switched off. Emulators installed later get theirs on the next update run |
| L3 + R3 close | The helper below, switched on and off through a UAC prompt |
| Controller wake rule | `enable-controller-wake.ps1`, and `-Disable` to switch it off, through a UAC prompt |
| Steam Big Picture at sign in | Steam's own `Run` registry entry with `-bigpicture`. Switching off puts back what was there |
| Xbox Game Bar off | Four per user registry values (`UseNexusForGameBarEnabled`, `ShowStartupPanel`, `AppCaptureEnabled`, `GameDVR_Enabled`) so the controller's Xbox button goes to Steam instead of opening Game Bar. With Game Bar uninstalled Windows still opens the `ms-gamingoverlay` and `ms-gamebar` links on the Xbox button, so this also points both at `systray.exe`, which quits at once, to stop the "find a program to run this link" prompt. Switching off puts back what each was and removes the keys it made |
| Steam Remote Play off | Sets `streaming_v2 > EnableStreaming` to `0` in every Steam account's `localconfig.vdf`, with Steam closed for a moment since Steam writes that file as it exits. Every PC gets the same game shortcuts, so with Remote Play on Steam can offer **Stream from** another PC on the Play button and keep picking it over the game on this one. It doesn't stop Steam from linking the two PCs, though. Linux shortcuts have ids of their own, so a Linux PC's shortcuts can no longer take over this PC's, or the other way round, even with Remote Play on. An account that logs in later, or Remote Play switched back on in Steam, shows as an update, and updating turns it off again. This PC can't be streamed to a phone or Steam Link while it's on. Switching off puts back what each account had |

**Your own emulators stay yours.** The first time the suite installs its own copy of an emulator, it copies only what games need from the copy you already have: saves, save states, system files, keys and cheats. Your settings, controller setups and per game options stay with your copy, so the suite's starts from the emulator's defaults plus the suite's own couch settings. Dolphin's per game files come along, since they hold its cheats. A copy an older suite set up with your settings has them deleted once, on its next update or the next time **Emulator settings** is checked, and then gets the suite's settings again. Saves, system files and cheats stay, and so does an mlc folder chosen for the suite's Cemu. A `.htpc-own-settings` file in the copy's data folder marks it as done.

**Linux only, not offered on Windows:** USB wake (a Linux kernel setting) and the emulator window rules (KWin; on Windows `play.py` places the windows instead).

### Emulators on Windows

Steam Input turns each controller into a numbered virtual Xbox pad, and **Emulator settings** binds the emulators to those pads by number, so players 1 to 4 work without setup. Player order follows Steam (Big Picture can reorder controllers while a game runs).

| Emulator | Players | What changes |
|---|---|---|
| RetroArch | 1 to 4 | Its own autoconfig maps every XInput pad. Fullscreen, Start + Select opens its menu, the cores the shortcuts use are downloaded, and NES, SNES, N64, Game Boy and Game Boy Color games get console bezels on the black bars (American by default, with a region list and a **Show console bezels** checkbox in the Emulator settings row). The bezels are untested on Windows |
| Dolphin | 1 to 4 | GameCube ports 1 to 4 and Wii Remotes with Nunchuk on XInput pads 0 to 3. Fullscreen, no stop prompt, shaders compiled in the background |
| PCSX2 | 1 and 2 | Ports 1 and 2 on XInput pads 0 and 1. Players 3 and 4 need the multitap, which some games trip over, so turn it on per game in PCSX2. The BIOS folder is pointed at `PS2 ROMs\ps2 bios` on the shared folder when there is one (it has to be dumped from your own console). Fullscreen, no setup wizard |
| Cemu | 1 to 4 | GamePad plus three Pro Controllers on XInput 0 to 3. Fullscreen, no update prompt, and a first `settings.xml` that skips the getting started dialog and names the default audio device |
| melonDS, Azahar | 1 | The DS and 3DS are single player, so the first pad. Fullscreen, and no Azahar update or close prompts. |

**Sharper 3D on an NVIDIA card.** When Windows lists an NVIDIA display adapter, Dolphin, PCSX2, melonDS and Azahar draw games at twice the console's resolution (`InternalResolution`, `upscale_multiplier`, `ScaleFactor` and `resolution_factor`). melonDS also moves from its software renderer to OpenGL, the one that scales. A scale or melonDS renderer you chose stays, and switching the settings off puts back what each was. Other cards keep each emulator's own resolution. Cemu has no resolution setting, and RetroArch's N64 core keeps its own.

**One screen or two.** `play.py` counts screens each time a game starts. With one screen, the emulator keeps its normal single window layout. With two, melonDS and Azahar open the bottom screen in its own window and Cemu opens the GamePad view, and `play.py` covers the second (non main) screen with that window while the game stays fullscreen on the main one. The split settings are put back when the game exits. `play.py` also adds each emulator's fullscreen flag, and closing it (Steam's Stop) closes the emulator too. While the game settles, it keeps every emulator window on the main screen: a window at least as big as the screen, or a borderless one covering nearly all of it, was meant to be fullscreen and is put exactly on it (an emulator can go fullscreen from a window it saved off to one side, as melonDS did, and melonDS has also come up borderless a few dozen pixels short with the taskbar showing below), and a smaller window partly off the screen moves back inside. Minimized and maximized windows and the bottom screen window are left alone, and it stops once the windows stay put for about 10 seconds. Steam starts `play.py`, which has no window, so **Resume game** in Big Picture has nothing to hand the focus back to. For the whole game `play.py` watches the active window, and when the focus leaves Steam for anything but the emulator it brings the emulator's main window back to the front. It also passes the emulator its environment explicitly, with `SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS=1` added. Steam's `logs\gameprocess_log.txt` showed Steam counting the emulator as part of the game only when the environment was passed this way; when the emulator inherited it, only `play.py` was tracked, and Steam Input then gave the emulator its Desktop configuration (`app: 413080` in `logs\controller.txt`), so the pad did nothing in it even after clicking back on it.

**The phone bottom screen.** With **Phone bottom screen** on, `play.py` also streams the second screen to Moonlight HTPC on a phone while a DS, 3DS or Wii U game runs. With one screen it uses the virtual screen described below. Without that, it streams the only screen, so the phone shows the whole game as the PC does, and the emulator keeps its single window layout. Azahar still gets the phone's motion, cameras and microphone for the game, and its own settings back afterwards. It writes `run.conf` beside the suite's Sunshine settings in `%LOCALAPPDATA%\htpc-suite\sunshine\config`, naming the screen by its Windows name (`output_name = \\.\DISPLAY2`, which the patched Sunshine takes as well as a device id) starts the suite's Sunshine from its folder with no window and no tray icon, ties it to `play.py` so Windows ends it with the game, and shows the pairing QR code without taking the focus. A Sunshine left on for **Open Sunshine page** makes way first. Sunshine sends touch to the screen it captures, so touch needs no mapping. Sunshine needs the PC's real screens: in an RDP session Windows replaces them with RDP's own, so test it at the PC. Each step goes to `play.log`. Sunshine also serves the phone's motion on `127.0.0.1:26760`, where Azahar (set only while the phone is in use, and only when its motion device is still the default) and Cemu's GamePad read it. **Both screens on the phone.** A DS or 3DS game set to both screens (its own choice, then the touch list, then **Show both screens on the phone**, as on Linux) gets a 768x1024 virtual screen right of every other screen, also when the PC has a second one. The second window stacks the top screen over the bottom one there, and the main screen keeps the layout with both. Sunshine reports the tall screen as portrait, so Moonlight HTPC streams upright. Every other game streams in landscape. Without the virtual screen, the game shows on the phone as if both screens were off.

**The laptop screen beside a TV.** With a TV connected and the lid open, [`laptop_panel.py`](../shared/suite/laptop_panel.py) makes the TV the main screen and turns on the laptop's own screen right of it for the bottom screen, at 1024x768 unless **Lower laptop screen to 1024x768** is cleared. Mirroring stops for the game. Windows never saves this layout, so loading the saved one puts the screens back. A small helper process does that when Steam ends the game's launcher first. A game that shows both screens on the phone uses the virtual screen and leaves the laptop screen as it is.

**The virtual screen.** **Use a virtual screen when this PC has one screen**, under **Sunshine**, is on by default and installs a display driver, [`virtual-display-htpc`](https://github.com/jsphgei-dot/virtual-display-htpc), so Windows asks for administrator rights when Sunshine is installed and when you turn it on or off. Installing it adds no screen. When a dual screen game starts on a PC with one screen, `play.py` ([`virtual_screen.py`](../shared/suite/virtual_screen.py)) asks the driver for a 1024x768 screen, puts it right of the main one, and puts the bottom screen window there. As on Linux, the main screen keeps the layout with both game screens. The screen stays while `play.py` keeps its connection to the driver open, so it goes away with the game, a crash included. The game waits at most 5 seconds for it. The driver is signed with a certificate made for that one build, whose private key is destroyed in the build. The suite checks the download against the SHA-256 in `shared/suite/release-pins`, and [`install-virtual-screen.ps1`](../windows/install-virtual-screen.ps1) adds the certificate to the PC's trusted roots and publishers. Turning the option off, uninstalling Sunshine or uninstalling the suite removes the driver, its device and the certificate.

**Tested how:** on this Windows 11 PC, one game per emulator was started through Steam (Pokemon Emerald, Mario Kart DS, Tetris Axis, Pac-Man World 2, Van Helsing and Kirby 64), and each opened fullscreen and ran. That PC had one screen and was used over Remote Desktop, whose 32 Hz display made RetroArch audio and Dolphin video stutter. The two screen split and real multiplayer still need trying on the TV.

**Tested how:** the shared Python core has unit tests that also load it as Windows (`python -m unittest discover -s shared/suite/tests`), and they pass on Windows 11 with Python 3.13. The installer has run on Windows 11 in Windows PowerShell 5.1 from a normal (not elevated) token: a first install on a PC with only the Microsoft Store `python.exe` alias, then update runs. Where each emulator puts its executable, and Developer Mode links to a network share, still need confirming on real hardware.

## L3 + R3 close helper

`l3r3-quit.exe` works the same as on Linux: the moment both sticks are pressed on any controller, it closes the focused window, the same as Alt+F4.

* **Every layout:** Xbox style controllers (including third party ones in X mode) are read through XInput. Nintendo and PlayStation layouts (including third party ones in Switch mode) are read as HID devices, where L3 and R3 are buttons 11 and 12 by convention.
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

1. **Autologin:** turn on **Automatic sign in** in HTPC Suite (System), see [Automatic sign in](#automatic-sign-in).
2. **Steam:** in Steam's settings, turn on "Run Steam when my computer starts", and under Interface turn on "Start Steam in Big Picture Mode".
3. **L3 + R3 helper:** installed as above; it starts at every logon.

## Automatic sign in

**Automatic sign in** (System) asks for the account's password and sets up the same automatic sign in Windows' own `netplwiz` setting and Sysinternals Autologon do. Anyone who can turn on the PC gets into the account, so use it only on a PC that stays at home.

* **Which account:** the one HTPC Suite runs as. A local account signs in on this PC, a domain account in its domain, and an account linked to a Microsoft account by that account's email. Work or school (Microsoft Entra) accounts can't sign in automatically, so the suite says so and changes nothing.
* **The password:** a Microsoft account needs its password, not the PIN. The suite checks it with Windows first, so a typo can't leave the PC stuck at the sign in screen. An account with no password leaves the box empty. The password goes to the elevated helper encrypted so only the same account can read it, and Windows keeps it as the LSA secret `DefaultPassword`, never as text in the registry.
* **What changes:** `AutoAdminLogon`, `DefaultUserName` and `DefaultDomainName` under `HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon`. If Windows Hello only sign in is on (`DevicePasswordLessBuildVersion`), which stops automatic sign in, it's turned off and its old value saved in `HKLM\SOFTWARE\HTPC\Autologin`.
* **Turning it off** sets `AutoAdminLogon` to 0, deletes the secret and puts Windows Hello only sign in back as it was.
* Hold Shift while Windows starts to stop it signing in once. A sign in policy from an organization can still override it.

## Wake from suspend

1. Enable USB wake from sleep in the BIOS.
2. Plug in the controller, then run from an elevated PowerShell:
   ```
   powershell -ExecutionPolicy Bypass -File .\enable-controller-wake.ps1
   ```
   It arms every wake capable device whose name looks like a controller, and lists everything allowed to wake the PC. Pass `-Match "<name pattern>"` to pick devices by name.

As on Linux, it depends on the controller: wired Xbox style controllers usually can wake the PC, and most wireless ones can't.

## Apps

| App | Windows |
|---|---|
| Switchfin | Windows zip from its GitHub releases |
| Steam | Official Windows installer |

Steam Input layouts in [`shared/steam-controller-layouts/`](../shared/steam-controller-layouts/) work on Windows too. Steam keeps them in `Steam\steamapps\common\Steam Controller Configs\<account>\config\<shortcut>\`, where `<shortcut>` is the shortcut's title in lower case with only letters, digits, dashes and underscores. When Steam game shortcuts are on, the suite places the shipped layout for any of its shortcuts whose title matches a layout folder and that has no layout yet, so a layout you change in Steam is never replaced. Uninstall takes back only the layouts it placed.
