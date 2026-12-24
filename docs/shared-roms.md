# Shared ROM folder

The games live on another PC and are shared over SMB. Each couch PC mounts that share and links each game into the `~/Emulation/roms` folders the emulators expect, with clean names. The games on the share are never changed.

```
 //SERVER/ROMs  (another PC, SMB over Tailscale)
        │  Shared ROM folder: mounts on first use, unmounts after 10 idle minutes
        ▼
 ~/Emulation/roms-share/3DS ROMs/Smash Bros 4.cci
        │  ROM library links: every 15 minutes, by the rules in rom-links.toml
        ▼
 ~/Emulation/roms/n3ds/Super Smash Bros. for Nintendo 3DS.cci  (a symlink)
        │  Steam game shortcuts
        ▼
 Steam shortcut "Super Smash Bros. for Nintendo 3DS" with pinned art
```

**Only put games you own on the share.** The suite ships no games, BIOS files, firmware or console keys, and doesn't download any. Dump them from your own consoles and cartridges. Emulators that need BIOS files or keys (PCSX2, melonDS for DSi, Cemu for disc images) look for them in `~/Emulation/bios` and their own data folders. On Linux the ROM links copy a PS2 BIOS dump kept in `PS2 ROMs/ps2 bios` into `~/Emulation/bios`, with its `.ROM0` main image also saved as the `.bin` name PCSX2 is set to.

## Setting it up

Both parts are opt in, from the tray app or the installer.

**Linux:**

```
linux/install.sh --rom-share //SERVER/ROMs   # asks for the share's user name and password
linux/install.sh --enable rom-links
```

**Windows** (turn on Developer Mode first, in Settings, System, For developers, so the suite can make links without admin rights):

```
.\windows\install.ps1 -RomShare \\SERVER\ROMs
.\windows\install.ps1 -Enable rom-links
```

In the tray app, ticking **Shared ROM folder** asks for the server, share name, user name and password.

### What it sets up

| | Linux | Windows |
|---|---|---|
| Mount | A systemd `.mount` plus `.automount` for `~/Emulation/roms-share`, after `tailscaled` | A folder link from `~\Emulation\roms-share` to `\\SERVER\ROMs` |
| Login | `/etc/htpc-suite/rom-share.cred`, readable only by root. The password is never in a unit file or on a command line | Windows Credential Manager (`cmdkey`) |
| Library links | `rom-links.timer`, every 15 minutes and 2 minutes after login | Scheduled task **HTPC ROM links**, every 15 minutes |

**The server name.** Type the name you know the PC by, like `sharepc`. When a Tailscale device has that name (ignoring case and dashes, so `share-pc` matches too), its Tailscale address is used, even if the PC is asleep at the time. That matters because many home routers answer *any* name with their own address: on the laptop's network `sharepc` resolves to the router. Otherwise the suite uses the address the name resolves to if it answers for file sharing, or the name as typed (with a note) so the share opens once the PC is reachable.

**Tailscale at startup (optional).** A share reached through Tailscale is away after a restart until Tailscale connects. On Linux, turn on **Tailscale at startup** under **System** to start its service with the PC. It needs Tailscale installed and signed in. Turning it off leaves Tailscale connected until the next restart, and uninstalling the suite turns it off only if the suite turned it on. On Windows, Tailscale's own installer sets this up.

If `/etc/fstab` already mounts something at `~/Emulation/roms-share`, the folder shows as **on** before the suite touches it. Switching it on with new details comments that fstab line out with a `#htpc-suite#` marker, and uninstall puts it back.

**When the share gives up.** A mount that fails twice within a moment, as it can at boot before the network is up, trips systemd's start limit, and its automount then stops for good, so every game on the share is missing until someone restarts it. The suite turns that limit off for the share mount (a drop in, `htpc-suite-retry.conf`, which also covers an fstab mount) and adds `htpc-share-heal.timer`, which starts a given up automount again every 3 minutes. **Restart services** in the tray app does the same at once. A share whose server dropped away keeps the kernel from freezing and blocks its own unmount, so the laptop fails to sleep over and over until it hangs. So a NetworkManager pre-down script (`/etc/NetworkManager/dispatcher.d/pre-down.d/50-htpc-share`) unmounts the share before any connection goes down, sleep included, while the server can still answer. When the server is already gone, the mount options `nohandlecache` and `echo_interval=5` make its requests fail within about 15 s, before the kernel gives up freezing at 20 s. The suite adds them to share units made before them. The automount mounts it again on the next use. A game started while the share is missing gets a few seconds for it to come back, then a banner over Big Picture says the shared folder isn't connected, instead of the emulator closing without a word.

Switching it off removes the units and the saved login. Uninstall also brings back any fstab line the suite set aside. The links already in `~/Emulation/roms` stay, since they're your library, and uninstall leaves them too.

## The link rules

`htpc-rom-links` reads `~/.config/htpc-suite/rom-links.toml`, placed from [`shared/suite/rom-links.toml`](../shared/suite/rom-links.toml) on first install and never overwritten after that, so edit it freely. Run `htpc-rom-links --dry-run` to see what would change, or just `htpc-rom-links` to apply it now.

It only ever creates or removes **symlinks that point into the share**. A real file in a roms folder (like a game copied in by hand) is left alone, and a game that disappears from the share loses its link on the next run. If the share is unreachable or empty, nothing changes.

| Key | Meaning |
|---|---|
| `share`, `roms` | Where the share is mounted and where the `~/Emulation/roms` folders are. `~` works on both platforms |
| `[[rule]]` | One block per share folder to system mapping. Several rules can read the same folder |
| `folder` | Folder inside the share, like `N64 ROMs/Keep` |
| `system` | Folder inside `roms`, like `n64` or `wiiu/roms` |
| `match` | File name patterns to link. With `dirs`, folder name patterns instead. `[[]` matches a literal `[` |
| `exclude` | Paths inside `folder` to leave out, like `DSi_Bios` |
| `recursive` | Also look in subfolders |
| `name = "folder"` | Name a game after the folder it sits in (DS dumps are often `GAME_ABCD01_00.nds` inside a folder with a real name) |
| `dirs` | Link each game **folder** that holds this file, like `title.tmd` for Wii U games |
| `skip` | Share paths never to link, written as `"3DS ROMs/file.cci"` |
| `[renames]` | Share path to link name, for files whose own name isn't the game's name |
| `disc = "gc"` or `"wii"` | Sort disc images by their header, so one folder can hold both. A GameCube rule also keeps images whose header can't be read |
| `guess` | `false` turns off the guessed rules below (on by default) |
| `ignore` | Top level share folders the guessed rules should leave alone, like `["Music"]` |

### Folders without a rule

A top level folder on the share that no rule mentions gets a rule guessed from its name: `3DS`, `DS`/`NDS`, `GBA`, `Game Boy Color`/`GBC`, `Game Boy`/`GB` (which takes `.gbc` games too), `N64`, `SNES`, `NES`, `PS2`, `PSP`, `Wii U`, and `Wii` or `GameCube` (sorted into `gc` and `wii` by disc header). Guessed rules look in subfolders, name a game after its folder when that's where it sits, and skip folders with `bios` or `nand` in the name. So a share laid out like the table below works with no editing, and a folder you add later is picked up on the next run. Write a rule for a folder to take over from the guess.

Bracketed tags like `[Game] [0005000010145c00]` are dropped from folder names automatically.

### Matching an existing library

`htpc-rom-links --capture` prints a `skip` list and `[renames]` table that reproduce the share links already in your roms folders.

## Systems on the share today

| Share folder | System | Emulator |
|---|---|---|
| `3DS ROMs` (`.cci`) | `n3ds` | Azahar |
| `3DS ROMs` (`.nds`), `NDS ROMs` | `nds` | melonDS |
| `Game Boy` (`.gb`, `.gbc`) | `gb`, `gbc` | RetroArch mGBA |
| `GBA ROMs` | `gba` | RetroArch mGBA |
| `NES ROMs` | `nes` | RetroArch Mesen |
| `SNES ROMs` | `snes` | RetroArch Snes9x |
| `N64 ROMs/Keep` (the curated set, not the full romset) | `n64` | RetroArch Mupen64Plus Next |
| `Wii ROMs` (GameCube and Wii discs, sorted by header; today all GameCube) | `gc`, `wii` | Dolphin |
| `PS2 ROMs` (`.iso`, `.chd`) | `ps2` | PCSX2 |
| `Wii U ROMs` (`[Game]` folders only) | `wiiu/roms` | Cemu |
| `Switch ROMs` (empty) | `switch` | none set up |

Wii U updates and DLC (`[Update]`, `[DLC]` folders) are installed from inside Cemu rather than linked. vWii titles (Skyward Sword, Kirby's Epic Yarn) and the Super Mario Maker data title are left out because Cemu can't run them. 3DS games in `.cia` files are linked from [the shared game list](#3ds-games-that-are-cia-files). One that is installed in Azahar is linked to its installed copy on each run, even while the share is away.

New games get Steam shortcuts on their own when **Steam game shortcuts** is on, see [Steam game shortcuts](steam-games.md#new-games).

## Game streaming cache

**Game streaming cache** in HTPC Suite (Games) makes a game start straight from the share as before, then copies the whole game to `~/.cache/htpc-stream` in the background while it plays. Once the copy is complete the game reads only from disk, so a lost network can't stop it.

* Finished copies are kept, so a game played again starts from disk. All copies together stay under the **Cache limit** beside the checkbox (5 GB by default). When a new game needs the room, the least recently played copies are deleted first. A game bigger than the whole limit plays from the network.
* Kept copies survive a restart and play with the share gone, since a finished game is found, listed and read from its copy alone. One whose game changed on the share since it was copied, or whose files are short, is deleted when the service starts.
* **Choose games to keep** beside the checkbox lists every streamed game with a Steam shortcut, most played on this PC first, with its size and whether it is kept. Checked games download in the background and are never deleted to make room. They count toward the cache limit, and recently played games share the rest, so the window won't save a choice bigger than the limit. A game you are playing or one that is already kept is not downloaded again, and a checked game keeps copying after you quit it.
* On Windows it works the same way through [WinFsp](https://winfsp.dev), a free file system driver (GPLv3 with an exception for free software like the suite). Turning the cache on downloads the WinFsp version `release-pins` names, checks its SHA-256 and signature, and installs it after one administrator prompt. Turning the cache off removes WinFsp only if the suite installed it. The copies go in `%LOCALAPPDATA%\htpc-stream`. See [Windows](windows.md).
* **Clear cache** beside the checkbox (or in the HTPC Suite panel in Big Picture, which also lists the kept games and their sizes) deletes every kept copy, including the games you chose to keep. A game that is open keeps its copy. An unfinished copy of a game you did not choose is deleted two minutes after its game closes.

* With it on, the ROM links point at `~/Emulation/roms-stream`, a read only mirror of the share served by the `htpc-stream` user service. Switching it off points them back at the share first.
* A game counts as played after 16 MB was read while it stayed open, so an emulator scanning its game list never starts a copy or pushes out kept games, even when the scan holds the files open for a long time. A game is the share entry two levels down, so a Wii U game folder copies as a whole.
* Before the copy is complete, a read that misses it goes to the share. If the share is gone, that read waits for it to come back (up to 10 minutes) instead of failing, so the game pauses rather than crashes.
* A game is not copied if that would leave less than 10 GB free. The log is `~/.local/share/htpc-suite/rom-stream.log`.
* Everything that reads from the share takes turns by priority: save sync first, then the copy of a game you just started, then the games picked in **Choose games to keep**, which download the most recently picked first. Between two jobs of the same kind, the newest goes first. A job that has to wait never stops: it slows to about 256 KB/s and speeds up again as soon as the jobs ahead of it end. The cache log says when a copy slows down and when it's back to full speed. Each running job leaves a small note in `~/.local/share/htpc-suite/share-jobs` (Windows: `%LOCALAPPDATA%\htpc-suite\share-jobs`), which the other jobs read.

The mirror uses FUSE (WinFsp's FUSE layer on Windows) through [mfusepy](https://github.com/mxmlnkn/mfusepy) (ISC license), bundled unchanged as `shared/suite/mfusepy.py`.

## The shared game list

`HTPC Suite/games.json` on the share lists every game all your PCs can have, so each one agrees on which games exist, what they're called and which art they use. A PC compares its own links and Steam shortcuts with it, and names every game that's missing with the reason.

**Update shared game list**, under Steam game shortcuts in HTPC Suite, reads the shared folder and writes the list. Run it on any PC after you add, replace or delete games. It takes about 10 seconds. From a terminal:

```
htpc-game-list scan             # update the list
htpc-game-list scan --dry-run   # only show what would change
htpc-game-list status           # how old the list is and what it holds
```

* **A replaced file is still the same game.** Its title, art, play time and saves carry over, and no second copy of it shows up in Steam. The scan matches a new file with an old game by its title, and a `.cia` by its title ID.
* **A deleted game** stays on the list as inactive, so it comes back as it was if you add it again. PCs stop expecting it.
* **When many games are gone at once**, the scan stops and keeps the old list, since that usually means a drive isn't connected. `--accept-missing` confirms that you deleted them.
* **Only one PC writes it at a time**, and the version before is kept as `games.json.bak`.
* **When the share is away**, a PC uses its own copy of the list, saved each time it reads the shared one. A list older than 2 days is mentioned in the output of `htpc-rom-links` and after a **Manual scan**.
* **Not on the list:** updates, add-ons and homebrew in the 3DS folder, a `.cia` of a game that is also there as a `.cci` or `.3ds` file, encrypted `.cia` files, which Azahar can't run, and games the `exclude` lines in `rom-links.toml` leave out. The scan names each one it left out.
* **Files that need attention:** an encrypted or damaged game file can't get a Steam shortcut, so every PC warns about it once and shows a button in HTPC Suite with the reason until it's replaced or deleted. `htpc-steam-games check` lists it too.

The same scan fills every Steam account's save index from the saves already on the share, so a game's saves are found before its first start on a PC. It only adds to an index. It never changes a save.

### 3DS games that are `.cia` files

The suite's Azahar opens a decrypted `.cia` straight from the share, like a `.cci`, so nothing has to be installed and the game can stream, be kept and be removed like any other. The scan puts each one on the list, and `htpc-rom-links` links it and adds its Steam shortcut. This needs the suite's Azahar from `2127.1.1-htpc8` on. Your own Azahar would ask to install the file, so without the suite's these games get no link, and `htpc-steam-games check` says why.

A game that is already installed in Azahar on a PC keeps using that copy. Updates and DLC in `.cia` files still have to be installed in Azahar.

## Save sync

**Save sync** in HTPC Suite (Games) keeps saves the same on every machine through a `Saves` folder at the top of the share, with one folder per Steam account (`Saves/<account id>`, plus an `account.json` naming it). It works like Steam Cloud:

* **Accounts follow Steam.** The emulators hold the saves of the Steam account logged in on that machine (the one logged in now, else Steam's auto login account). When another account logs in, the next sync (at the latest before the next game) moves the previous account's saves into a stash on the machine and brings the new account's back, so each person only ever sees their own saves. Switching works offline, stashed accounts keep syncing in the background, and a switch that gets interrupted finishes the same way on the next run instead of mixing two accounts. Saves already on a machine belong to the account logged in when sync first runs there.
* **The PC that hosts the share** can run the suite too: its share link points at its own share (or straight at the shared folder), and its saves sync like any other machine's.

* Every game plays from the saves on its own machine, so a lost network never touches a running game.
* Before a game starts, newer saves are pulled from the share (on a PC that has synced before, waiting at most half a minute, then playing from the local saves). After it closes, changed saves are pushed. On Linux this runs from `htpc-emu`, on Windows from the suite's game launcher.
* Each Steam account keeps an index of each game's save files, `games.json` in its folder under `Saves`. **Update shared game list** fills it from the saves already on the share, and after a game closes, the saves that changed while it ran join its entry. Before a game starts, a game in the index has only its own saves checked, which takes about a second even over a far share. A game not in it yet gets the full check, newest saves first. Only one PC changes an account's index at a time: it holds `games.json.lock`, which another PC takes over once it's 2 minutes old.
* The first sync starts as soon as **Save sync** is on, and tries again every minute while the share can't be reached. It steps aside, between files, for a game that's starting, and goes on afterwards.
* On a new PC, a game doesn't open until its emulator's saves have arrived once, since starting without them would make a new save that conflicts with yours. If they take too long for Steam to still attach to the emulator, a message says they're on their way, and another says when to start the game again. If the share can't be reached, the message offers **Play anyway**, which lets a game start without them for the next 10 minutes. The messages come from the tray app.
* Every 15 minutes the tray app retries anything that could not sync, skipping while an emulator runs.
* When two machines both changed the same save, neither copy is touched. The tray sends a notification and **Choose which saves to keep** shows when each copy was written. The copy you don't keep stays in `~/.local/share/htpc-suite/save-backups` (Windows: `%LOCALAPPDATA%\htpc-suite\save-backups`) for 30 days, as does every save a pull replaced.
* Copies land under a temporary name and replace the old file in one step, so a drop mid copy leaves the old save whole. A sync never deletes a save: one removed on one machine comes back from the share.

Only real saves sync, read from each emulator's own settings: melonDS `.sav` files, PCSX2 saves (one folder per game, see below), Dolphin GameCube cards and Wii save data, Azahar save data and extdata (never installed games), Cemu game saves under `mlc01/usr/save` and RetroArch saves. Save states stay on each machine. `htpc-save-sync status` shows the state, `htpc-save-sync sync` runs one by hand and the log is `save-sync.log` next to the backups. Each save sent, brought in, in conflict or failing goes in the log as it happens, between a line when the sync starts and one when it finishes with how long it took and what changed, and a long folder logs how far it has got every 10 seconds. **Show sync log** on the Save sync row in HTPC Suite follows the log live.

**Sync progress and reminders.** Turn on **Show sync notifications** on the Save sync row to see syncs as they happen. It's off until you turn it on.

* **Progress.** A save sync shows a notification with how many saves it has checked and how many it sent or brought in, once it has moved a save or has run for 10 seconds, so the quick check every 15 minutes stays quiet. A game download shows its size, how much has arrived, the speed and the time left, with **Pause downloads**. Nothing shows while a game runs: a download started by the game shows once the game closes, if it's still going.
* **Games not synced.** After each sync the suite lists the games whose saves on this PC differ from the shared folder, by each Steam account's game index, for the account signed in only. Once after the tray starts (after its first sync) and then once a day for each game still on the list, a notification names them, with **Sync now** and **Show details**. **Show sync status** on the row opens the same list.
* **Before a game.** When the check before a game can't reach the shared folder or runs out of time, a message over the game says a newer save from another PC may be missing, and the game stays on the list until a sync checks it.
* **The shared folder away.** When the shared folder can't be reached and saves are waiting, one notification says so, and another says when every save is on it again.
* **Shutdown and sleep.** On Linux, while a sync copies a save, shutdown and sleep wait the system's delay (a few seconds) so the copy isn't cut off.

On Linux the notifications go to the desktop's notification service and update in place, with a progress bar and buttons. On Windows they show through the tray icon, only as a job starts and ends and without buttons, and shutdown doesn't wait. Neither shows in Steam's Big Picture or Gaming Mode, which is why the message before a game uses the banner over Steam instead.

**RetroArch core folders.** A RetroArch that sorts saves by core stores them like `Snes9x/Game.srm`. On a PC whose RetroArch keeps saves in one folder, save sync copies each one up so the game finds it. It never replaces a save already there, and it copies nothing when two core folders hold different versions of the same save. Those cases are written to the log.

**PS2 memory cards.** A PCSX2 card file holds every game's saves in one file, so two machines' cards could only replace each other. Save sync turns each blank card PCSX2 uses into a folder memory card (PCSX2 supports both). A card that already holds saves stays untouched, and its saves don't sync, until `save_sync.py convert-cards` is run on that PC. Converting works like this: every save becomes its own folder, the card's first block becomes `_pcsx2_superblock` so PCSX2 still sees a formatted card, and the old card file stays next to it as `Mcd001.ps2.htpc-suite.bak`. Each file is read back before the swap, a card that looks unusual is left as it is (and logged), and it never runs while PCSX2 is open. PCSX2's own `_pcsx2_index` files don't sync, and the superblock only goes to a machine that has none and stays put when Steam accounts switch.

## Sharing the folder

On the PC that has the games, run the share setup script. It works without HTPC Suite installed.

* **Linux** (Bazzite, Fedora): download [`linux/share-setup.sh`](../linux/share-setup.sh) and run `bash share-setup.sh`. It asks for your password.
* **Windows** (10 or 11): download [`windows/share-setup.ps1`](../windows/share-setup.ps1) and run `powershell -ExecutionPolicy Bypass -File share-setup.ps1`. Windows asks for permission.

It asks for the folder that holds your games (or pass it as the first argument), then:

1. Makes a `htpc-share` account with a generated password, hidden from the sign in screen on Windows.
2. Creates the console folders (`3DS ROMs`, `NDS ROMs` and so on) plus `Saves` and `HTPC Suite`, and lets the account read the games and change only those two folders. Linux does this with ACLs and labels the folder for Samba under SELinux. Windows uses folder permissions with a deny on changes to the games.
3. Shares the folder as `ROMs` (`--name` or `-Name` picks another name), reachable only from the home network and Tailscale, and opens the firewall for those alone. Linux installs Samba where it can.
4. Offers to install Tailscale and sign in.
5. Writes `htpc-share.zip` (home folder on Linux, Desktop on Windows), locked with a short password it shows. It holds `htpc-share.json` for the suite and `HTPC share setup.txt` with the steps and details for people.

Carry the zip to each PC that plays, on a USB stick or with Tailscale's file sending. There, turn on **Shared ROM folder**, select **Use a share file**, choose the zip and enter its password. Delete the zip once every PC is set up. Running the script again keeps the share's password and writes a new zip, and `--undo` (`-Undo` on Windows) takes back every change it made, apart from the folders, the saves in them and Tailscale.

The zip uses the classic zip password, so File Explorer and every unzip tool open it. That stops someone who finds the file, not a determined attacker, so keep it private.

**Sleep.** A PC that shares games doesn't know someone is playing. A game that is already loaded keeps running, but a new one can't start while the PC sleeps, so keep it awake while people play or wake it first. Never forward port 445 on a router, since that puts the share on the internet.
