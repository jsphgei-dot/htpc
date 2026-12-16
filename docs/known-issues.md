# Known issues and lessons

## By design

### L3 + R3 closes the YouTube kiosk instantly, without its exit menu

L3 + R3 is the one combo on every controller layout (Xbox, Nintendo, PlayStation), so it's the universal "get me out" button, at two levels:

1. **`l3r3-quit` is the primary defense.** It's always on and instant, and closes whatever is focused, so nothing (a stray popup, a frozen app) can strand you at the couch. On this laptop it closes the kiosk the moment both sticks go down.
2. **The kiosk has its own L3 + R3 exit menu,** so a standalone install (Windows, or a machine without `l3r3-quit`) exits with the same combo. On this laptop the helper acts first, so that menu doesn't appear, which is intended.

Don't change either side to separate them.

## Open

### `usb-wake.service` fails on every boot

Harmless, since wake works, but the unit shows as failed. Details and the fixed version are in [Boot to couch](boot-to-couch.md#wake-from-suspend).

### Leftover `~/.local/bin/kdeconnectd`

A capability free copy of the KDE Connect daemon, from the workaround below. No longer needed since Bazzite 44.20260929, and safe to delete.

### Wii U games stall when the CPU cores' clocks disagree (Linux)

On `redacted` (Ryzen 7 4700U, BIOS V1.06) the kernel's clock watchdog wrongly rejected the CPU clock (TSC) at every boot and left the cores unaligned. After a deep sleep, CPU 0 kept its count while the other seven restarted from zero, 18.9 hours apart. Cemu's emulated clock never runs backward, so it froze whenever its reading moved off CPU 0. Games stalled on their first screen or near 0 FPS, Kirby 64 was unplayable, and Cemu could hang on close.

The kernel setting `tsc=nowatchdog` keeps the cores aligned. Set it with `sudo rpm-ostree kargs --append-if-missing=tsc=nowatchdog` and reboot. To check for the problem, read `/sys/devices/system/clocksource/clocksource0/current_clocksource`, which should say `tsc`. The suite doesn't detect or apply this yet (`BUG-49`), and only one short deep sleep has been checked.

### The laptop can't sleep while the game share is not answering

With Tailscale on and the share not answering, the kernel waits on the share's close work, freezing fails after 20 s and the laptop wakes straight back up (`BUG-50`). Turning Tailscale off before sleeping avoids it.

### Cemu crashes while loading when Windows has no sound output (Windows)

Cemu 2.6 closes with code 0xC0000409 while loading a game when the Windows session has no sound device, right after its log says "can't initialize tv audio: failed to find selected device" (`BUG-99`). It showed up in an RDP session with sound turned off. Connect with sound on, or plug in an output, and the game loads.

## Lessons

### Another PC's shortcut took over the kiosk on the laptop (Linux)

On 8 November 2026 the kiosk on the laptop tried to start on redacted instead. Both PCs were signed in to the same Steam account, and Steam Remote Play (which finds the other PC even over Tailscale) merges the other PC's shortcuts into the library. The suite gave every shortcut the same id on Windows and Linux, so all 96 suite shortcuts collided at every login. Steam's `console_log.txt` shows `sanitize shortcut app id ... key already in use in m_mapAppIdToShortcut` for each one. Whichever set Steam loaded first kept the ids. For days the laptop's own shortcuts won. After an account switch redacted connected one second before the laptop's shortcuts loaded, so its `youtube-tv-kiosk.exe` took id 2499359185, and the kiosk's Play button started a remote launch (`remote_connections.txt`: `starting appid 2499359185 on ... (redacted)`). The local `shortcuts.vdf` never changed, which is why the files looked fine.

Linux shortcuts now get ids of their own (`steam_games.local_id`), and the suite moves existing ones to them with their art, play time and Steam Input choice. After the move Steam logged in with no collisions while redacted was connected. **Steam Remote Play off** is on as well, but it doesn't stop the link: with `EnableStreaming` at `0` the laptop still connected to redacted, so the separate ids are what prevent this.

### Steam Input only reaches an emulator that starts within about 11 s (Windows)

Steam attaches a program to a game (and gives it the game's controller layout) only when the program starts running within roughly 11 to 15 s of Steam launching the shortcut. In tests on 4 November 2026, melonDS started at 3, 10 and 11 s was attached, and at 15, 25 and 40 s it wasn't. One created at once but kept paused for 47 s wasn't attached either, though the Steam overlay loaded into it, so starting the process early doesn't help. It has to run early.

An emulator Steam hasn't attached to gets the **Desktop** layout. melonDS and Azahar read pads through SDL, and Steam tells SDL (`SDL_GAMECONTROLLER_IGNORE_DEVICES`) to ignore the real pad and read only Steam's virtual one, which does nothing on Desktop. So the pad is dead in the game. Cemu, Dolphin, PCSX2 and RetroArch read XInput, which ignores that, so they keep working even unattached (Cemu was never attached in any launch in Steam's logs and Kirby 64 still played).

What pushed melonDS past the limit was the save sync before the game: it waited up to 10 s for the lock while another sync (the tray's background sync, or the full sync after the previous game) held it, up to 10 s more for the share, and then the sync itself took up to 16 s over a slow share. Now the whole sync before a game stops after 8 s (`save_sync.GAME_DEADLINE`), between files so nothing is half copied, and the rest syncs after the game. The lock and share waits are 3 s each, and the sync after a game covers only that emulator's saves, so the lock is free in seconds. The tray does the full sync on its timer.

### A game opening behind another window gets no controller (Windows)

Steam gives the controller only to the focused window, and Windows won't let a newly started program take the focus from a window someone used moments ago. A terminal kept the focus while melonDS opened behind it, and no press reached the game. `play.py` now brings the emulator to the front once its window shows (up to 5 tries, logged in `play.log`), and the suite shows a **Game behind another window** popup if the emulator never had the focus in its first 30 s.

### Azahar hung before its window (Windows)

From the afternoon of 4 November 2026, Azahar stopped 0.12 s into starting, before any window, on every launch and even when started by hand. Its log stopped right after SDL started. With `SDL_JOYSTICK_RAWINPUT=0` it started at once, so `play.py` now starts every emulator with that setting. SDL reads Xbox pads through XInput without the Raw Input driver, and Steam Input's virtual pads come through XInput anyway; melonDS, Azahar, Dolphin, PCSX2, Cemu and RetroArch were each tested controllable with it. Why Raw Input started hanging is unknown.

While it hung, Big Picture sat on its launch screen, and its "B to abort" did nothing, even clicked with a mouse. Now any emulator that shows no window within 45 s gets a **Game stuck starting** popup, and `play.py` ends it at 120 s, which clears Steam's launch screen.

### A game showing as playing after L3 + R3 (Windows)

L3 + R3 closed melonDS straight away, but `play.py` then ran the save sync after the game over the share, and Steam shows the game as playing until `play.py` ends. That took 12 to 45 s or more, and pressing Stop killed the sync partway. Now `play.py` hands that sync to the tray and ends within about 2 s. Without the tray running it still syncs itself, as before. An emulator that keeps running with no window for 20 s is ended too.

### Logs for game launches (Windows)

In `%LOCALAPPDATA%\htpc-suite`:

* `play.log`: every step of every launch, with the seconds since Steam started it: the save sync time, when the emulator started, when Steam attached to it, each controller layout Steam switched to and what had the focus then, window changes, L3 + R3 presses, the exit and the handoff.
* `steam-input.log`: one line per launch (`OK` or `ISSUE ...`) with the timings, and a line for each issue with its next steps. A launch whose `play.py` was killed before finishing is reported at the next launch.
* `steam-input-events.jsonl`: the issues the tray shows. The tray shows a notification and a banner over the game that never takes the focus. The banner says "Press any button to continue" and goes on any controller press, a click, after 30 s, or when the game closes. On Linux the YouTube TV kiosk's errors go to its own `~/.local/state/youtube-tv-kiosk/errors.jsonl`, and the tray shows them the same way. **Where things are** in the suite window lists every log with its path.

To test a launch from a terminal, with Steam open: `python steam_input_check.py test "Pokemon White"` starts the shortcut, closes the emulator the way L3 + R3 does and prints the timeline and result. Add `--delay 20` to start the emulator 20 s late on purpose. `python steam_input_check.py report` lists the last results.

To test that a game takes controller input, turn on **Virtual test controller** in HTPC Suite (it installs the ViGEmBus driver) and run `python steam_input_check.py pad "<game>" "<steps>"`. It presses buttons on a virtual Xbox 360 pad that Steam Input treats like a real one and saves a screenshot after every step. How to write the steps for a game, and the ones verified for each emulator, are in `CLAUDE.md` at the top of the repo.

### Emulator Flatpaks got the Desktop controller layout (Linux, Steam 64 bit client)

Steam's update to its 64 bit client on 13 November 2026 changed how it matches windows to games. It gives a game its layout only while a window of a process it tracks has the focus, and it finds that process from the window's X11 connection (it discards `_NET_WM_PID` 2 from a sandbox as invalid). It registers processes as they start through its launcher, which never reaches the processes inside a Flatpak sandbox. The old 32 bit client gave a running game its layout anyway; the new one gave the Desktop layout (413080). Setting `STEAM_GAME` or `_NET_WM_PID` on the window, or moving the sandbox into Steam's game scope, changed nothing. `htpc-emu` now routes the emulator's X11 connection through `htpc-x11-relay`, a process Steam tracks (`BUG-14`). To check a launch: `~/.local/share/Steam/logs/controller.txt` should show `Queueing activation for controller: N app: <the shortcut's signed appid>`, not 413080. The relay lives in `htpc-steam-app`, which `htpc-emu` sources and which any other Flatpak shortcut (Switchfin) runs directly. It also keeps the program off Wayland (`--nosocket=wayland --socket=x11`), since Steam never matches a native Wayland window to a game. Switchfin's shortcut missed both until `BUG-54`, so Steam kept it on the Desktop layout and the pad drove Steam's mouse and keyboard input on top of Switchfin.

### melonDS froze and L3 + R3 couldn't close it (Linux)

An emulator holds several X11 connections, and all of them pass through `htpc-x11-relay`. The relay used to wait on a full connection, which stopped the replies on the others, so melonDS froze waiting on XWayland (`BUG-43`). The relay must never wait on one connection. To diagnose a similar freeze, compare the queues in `ss -xnp` and read the emulator's stacks with `gdb`, using `set sysroot /proc/<pid>/root` for a Flatpak.

### A game showing as playing after it closed (Linux)

Steam's launcher adopts every process the game starts, so the save sync after the game, started with `setsid` by the couch hook, kept the game playing for up to two minutes. The hook now hands that sync to the tray as `play.py` does on Windows (`BUG-15`).

### 3DS games closed at once because the share mount gave up (Linux)

On 4 November 2026 at 22:25, 20 s after boot, the game cache touched `~/Emulation/roms-share` before the network was up. The mount failed twice in the same second with "Network is unreachable", systemd's start limit tripped, and the automount ended as `mount-start-limit-hit`. It stayed off for 19 hours, so only the games copied to the laptop existed. Azahar logged `Failed to obtain loader` for every other 3DS game and closed in about a second with nothing on screen, and save sync logged "share unreachable" every 15 minutes. **Restart services** didn't help, since it only restarted user services. The fix is in [Shared ROM folder](shared-roms.md): no start limit, a reconnect timer, the button reconnecting the share, and a banner when a game's file is missing.

### A suite update failed at the password step after a system upgrade (Linux)

On 12 December 2026 on `redacted`, a `dnf upgrade` moved Qt to 6.12.1 while the session ran on 6.12.0. When the suite update asked for the password to install system files, KDE's password agent crashed (`uses incompatible Qt library`), `pkexec` said Not authorized, and the update went back and was skipped with no popup, so the suite looked up to date while 23 commits behind (`BUG-72`). Now the installer checks for a password agent older than its own libraries and asks for a restart first, and an update stopped at the password step goes back with a banner and is offered again. After a Fedora upgrade, restart before updating the suite.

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
