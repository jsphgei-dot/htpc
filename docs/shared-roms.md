# Shared ROM folder

The games live on another PC on the tailnet and are shared over SMB. The laptop mounts that share and links each game into the folders EmuDeck and the emulators expect, with clean names. Nothing on the share is ever changed.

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

**Only put games you own on the share.** The suite ships no games, BIOS files, firmware or console keys, and doesn't download any. Dump them from your own consoles and cartridges. Emulators that need BIOS files or keys (PCSX2, melonDS for DSi, Cemu for disc images) look for them in `~/Emulation/bios` and their own data folders.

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

If `/etc/fstab` already mounts something at `~/Emulation/roms-share` (as the laptop's hand made setup did), the folder shows as **on** before the suite touches it. Switching it on with new details comments that fstab line out with a `#htpc-suite#` marker, and uninstall puts it back.

Switching it off removes the units and the saved login. Uninstall also brings back any fstab line the suite set aside. The links already in `~/Emulation/roms` stay, since they're your library, and uninstall leaves them too.

## The link rules

`htpc-rom-links` reads `~/.config/htpc-suite/rom-links.toml`, placed from [`shared/suite/rom-links.toml`](../shared/suite/rom-links.toml) on first install and never overwritten after that, so edit it freely. Run `htpc-rom-links --dry-run` to see what would change, or just `htpc-rom-links` to apply it now.

It only ever creates or removes **symlinks that point into the share**. A real file in a roms folder (like a game copied in by hand) is left alone, and a game that disappears from the share loses its link on the next run. If the share is unreachable or empty, nothing changes.

| Key | Meaning |
|---|---|
| `share`, `roms` | Where the share is mounted and where the EmuDeck roms folders are. `~` works on both platforms |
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

Bracketed tags like `[Game] [0005000010145c00]` are dropped from folder names automatically.

### Matching an existing library

`htpc-rom-links --capture` prints a `skip` list and `[renames]` table that reproduce the share links already in your roms folders. That's how the shipped file was made from the laptop's hand made links: rebuilt into a scratch folder, it gives the same 129 links, name for name.

## Systems on the share today

| Share folder | System | Emulator |
|---|---|---|
| `3DS ROMs` (`.cci`) | `n3ds` | Azahar |
| `3DS ROMs` (`.nds`), `NDS ROMs` | `nds` | melonDS |
| `GBA ROMs` | `gba` | RetroArch mGBA |
| `NES ROMs` | `nes` | RetroArch Mesen |
| `SNES ROMs` | `snes` | RetroArch Snes9x |
| `N64 ROMs/Keep` (the curated set, not the full romset) | `n64` | RetroArch Mupen64Plus Next |
| `Wii ROMs` (actually GameCube discs) | `gc` | Dolphin |
| `PS2 ROMs` (`.iso`, `.chd`) | `ps2` | PCSX2 |
| `Wii U ROMs` (`[Game]` folders only) | `wiiu/roms` | Cemu |
| `Switch ROMs` (empty) | `switch` | none set up |

Wii U updates and DLC (`[Update]`, `[DLC]` folders) are installed from inside Cemu rather than linked. vWii titles (Skyward Sword, Kirby's Epic Yarn) and the Super Mario Maker data title are left out because Cemu can't run them. 3DS `.cia` files need installing in Azahar first, so they aren't linked either.
