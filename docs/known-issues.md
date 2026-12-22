# Known issues and lessons

## Open

### Wii U games stall when the CPU cores' clocks disagree (Linux)

On some Ryzen laptops the kernel's clock watchdog wrongly rejects the CPU clock (TSC) at boot and leaves the cores unaligned. After a deep sleep, one core keeps its count while the others restart from zero. Cemu's emulated clock never runs backward, so it freezes whenever its reading moves to another core. Games stall on their first screen or near 0 FPS, and Cemu can hang on close.

The kernel setting `tsc=nowatchdog` keeps the cores aligned. On Bazzite, set it with `sudo rpm-ostree kargs --append-if-missing=tsc=nowatchdog` and reboot. To check for the problem, read `/sys/devices/system/clocksource/clocksource0/current_clocksource`, which should say `tsc`. The suite doesn't detect or apply this yet.

### The PC can't sleep while the game share is not answering

With Tailscale on and the share not answering, the kernel waits on the share's close work, freezing fails after 20 s and the PC wakes straight back up. Turning Tailscale off before sleeping avoids it.

### Cemu crashes while loading when Windows has no sound output (Windows)

Cemu 2.6 closes with code 0xC0000409 while loading a game when the Windows session has no sound device, right after its log says "can't initialize tv audio: failed to find selected device". It shows up in an RDP session with sound turned off. Connect with sound on, or plug in an output, and the game loads.

## Lessons

### Another PC's shortcuts can take over this PC's (Linux)

When two PCs are signed in to the same Steam account, Steam Remote Play (which finds the other PC even over Tailscale) merges the other PC's shortcuts into the library. If both PCs give a shortcut the same id, Steam keeps whichever it loaded first, and the Play button can start the game on the other PC. Steam's `console_log.txt` then shows `sanitize shortcut app id ... key already in use in m_mapAppIdToShortcut`, while the local `shortcuts.vdf` looks fine.

Linux shortcuts get ids of their own (`steam_games.local_id`), and the suite moves older ones to them with their art, play time and Steam Input choice. **Steam Remote Play off** doesn't stop the link on its own: with `EnableStreaming` at `0` Steam still connects to the other PC, so the separate ids are what prevent this.

### Steam Input only reaches an emulator that starts within about 11 s (Windows)

Steam attaches a program to a game (and gives it the game's controller layout) only when the program starts running within roughly 11 to 15 s of Steam launching the shortcut. A process created at once but kept paused isn't attached either, so it has to run early.

An emulator Steam hasn't attached to gets the **Desktop** layout. melonDS and Azahar read pads through SDL, and Steam tells SDL (`SDL_GAMECONTROLLER_IGNORE_DEVICES`) to ignore the real pad and read only Steam's virtual one, which does nothing on Desktop. So the pad is dead in the game. Cemu, Dolphin, PCSX2 and RetroArch read XInput, which ignores that, so they keep working even unattached.

So the save sync before a game stops after 8 s (`save_sync.GAME_DEADLINE`), between files so nothing is half copied, and the rest syncs after the game. A game already in its account's game index checks only its own saves, so it finishes well within that. The lock and share waits are 3 s each, and the sync after a game covers only that emulator's saves, so the lock is free in seconds. The tray does the full sync on its timer, and that sync steps aside for a game that's starting. On a PC whose first sync isn't done, a game that can't get its saves in that time isn't started at all (see [Save sync](shared-roms.md#save-sync)).

### A game opening behind another window gets no controller (Windows)

Steam gives the controller only to the focused window, and Windows won't let a newly started program take the focus from a window someone used moments ago. `play.py` brings the emulator to the front once its window shows (up to 5 tries, logged in `play.log`), and the suite shows a **Game behind another window** popup if the emulator never had the focus in its first 30 s.

### SDL's Raw Input driver can hang an emulator before its window (Windows)

Azahar has hung before any window with SDL's Raw Input driver. `play.py` starts every emulator with `SDL_JOYSTICK_RAWINPUT=0`. SDL reads Xbox pads through XInput without it, and Steam Input's virtual pads come through XInput anyway.

Any emulator that shows no window within 45 s gets a **Game stuck starting** popup, and `play.py` ends it at 120 s, which clears Big Picture's launch screen.

### A game showing as playing after it closed

Steam shows a game as playing until its launcher ends, and the save sync after the game would keep it open. On Windows `play.py` hands that sync to the tray and ends within about 2 s, and an emulator that keeps running with no window for 20 s is ended too. On Linux the couch hook hands it to the tray the same way, since Steam's launcher adopts every process the game starts. Without the tray running, the launcher syncs itself.

### Logs for game launches (Windows)

In `%LOCALAPPDATA%\htpc-suite`:

* `play.log`: every step of every launch, with the seconds since Steam started it: the save sync time, when the emulator started, when Steam attached to it, each controller layout Steam switched to and what had the focus then, window changes, L3 + R3 presses, the exit and the handoff.
* `steam-input.log`: one line per launch (`OK` or `ISSUE ...`) with the timings, and a line for each issue with its next steps. A launch whose `play.py` was killed before finishing is reported at the next launch.
* `steam-input-events.jsonl`: the issues the tray shows. The tray shows a notification and a banner over the game that never takes the focus. The banner says "Press any button to continue" and goes on any controller press, a click, after 30 s, or when the game closes. An add-on can keep its own error log, which the tray shows the same way. **Where things are** in the suite window lists every log with its path.

To test a launch from a terminal, with Steam open: `python steam_input_check.py test "<game>"` starts the shortcut, closes the emulator the way L3 + R3 does and prints the timeline and result. Add `--delay 20` to start the emulator 20 s late on purpose. `python steam_input_check.py report` lists the last results.

To test that a game takes controller input, turn on **Virtual test controller** in HTPC Suite (it installs the ViGEmBus driver) and run `python steam_input_check.py pad "<game>" "<steps>"`. It presses buttons on a virtual Xbox 360 pad that Steam Input treats like a real one and saves a screenshot after every step.

### Emulator Flatpaks get the Desktop controller layout (Linux, Steam 64 bit client)

Steam's 64 bit client gives a game its layout only while a window of a process it tracks has the focus, and it finds that process from the window's X11 connection (it discards `_NET_WM_PID` from a sandbox as invalid). It registers processes as they start through its launcher, which never reaches the processes inside a Flatpak sandbox, so an emulator Flatpak gets the Desktop layout (413080). `htpc-emu` routes the emulator's X11 connection through `htpc-x11-relay`, a process Steam tracks. To check a launch: `~/.local/share/Steam/logs/controller.txt` should show `Queueing activation for controller: N app: <the shortcut's signed appid>`, not 413080. The relay lives in `htpc-steam-app`, which `htpc-emu` sources and which any other Flatpak shortcut (Switchfin) runs directly. It also keeps the program off Wayland (`--nosocket=wayland --socket=x11`), since Steam never matches a native Wayland window to a game.

An emulator holds several X11 connections, and all of them pass through the relay, so the relay must never wait on one connection, or the others stop and the emulator freezes. To diagnose a similar freeze, compare the queues in `ss -xnp` and read the emulator's stacks with `gdb`, using `set sysroot /proc/<pid>/root` for a Flatpak.

### Games closed at once because the share mount gave up (Linux)

A mount that fails twice in the same second, as it can at boot before the network is up, trips systemd's start limit, and the automount then stops for good. Only games copied to the PC exist, emulators close in about a second with nothing on screen, and save sync logs "share unreachable". The fix is in [Shared ROM folder](shared-roms.md): no start limit, a reconnect timer, the button reconnecting the share, and a banner when a game's file is missing.

### A suite update failed at the password step after a system upgrade (Linux)

When a system upgrade moves Qt while the session still runs on the old one, KDE's password agent crashes (`uses incompatible Qt library`) and `pkexec` says Not authorized. The installer checks for a password agent older than its own libraries and asks for a restart first, and an update stopped at the password step goes back with a banner and is offered again. After a system upgrade, restart before updating the suite.
