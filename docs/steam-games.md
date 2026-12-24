# Steam game shortcuts

Steam ROM Manager (SRM) guesses each game's title and art from its file name. It often picks the wrong art or title, and every rescan risks new wrong guesses. **Steam game shortcuts** replaces that with a pinned list: every game's title, launch line and SteamGridDB art is written down once in a manifest, and reinstalling gives exactly the same shortcuts.

Switch it on from the tray app or with `linux/install.sh --enable steam-games` (`-Enable steam-games` on Windows).

## What it does

* Adds a shortcut for every manifest entry whose game is linked on this machine (or whose app is installed). Games that aren't there are skipped, so one manifest serves every machine.
* Keeps each shortcut's **app ID** exactly as it was captured. Steam files art, playtime and controller layouts under that ID, so nothing already set up gets orphaned.
* Leaves shortcuts it doesn't manage alone, and remembers the original fields of any existing shortcut it takes over.
* Places art from SteamGridDB: the pinned image when there is one, otherwise the top ranked image for the pinned game. Art already in Steam for a shortcut is kept on first run, so nothing changes until you fix an entry.
* Puts every game in a library collection for its console (Nintendo 3DS, Nintendo DS, GameCube, Wii U, PlayStation 2 and so on), so new games land in the right place too. A collection you already have with that name (in any letter case) is used as it is. A game you take out of its collection in Steam stays out.
* Puts every shortcut that isn't a console game in an **Apps** collection: Switchfin, HTPC Settings, and any app added to the manifest. An app keeps "HTPC Suite" as its label when it shares a name with one of your shortcuts.
* Closes Steam while it writes (Steam rewrites `shortcuts.vdf` on exit) and starts it again in Big Picture if it was running.

Collections live in Steam's cloud storage file (`userdata/<account>/config/cloudstorage/cloud-storage-namespace-1.json`). Each one is written with the current time as its version, as Steam ROM Manager does, so Steam keeps the local copy and syncs it up.

Linux and Windows PCs on one Steam account share its collections but use different ids for the same game, so the suite puts both ids in, whichever PC writes the collection. Steam Cloud can still bring down an older or empty copy of a collection from another PC on the same account. Each run of the ROM link timer checks every suite collection against the games the suite put in it. When games are missing and you didn't take them out, it puts them back. It checks only while Steam is closed, since an open Steam can show a collection its file on disk doesn't have yet. `htpc-steam-games drifted` lists the accounts affected. A collection you deleted in Steam is left deleted.

Switching it off removes the shortcuts it added, takes its games back out of the collections (and removes the console collections it made once they are empty), restores the ones it changed, deletes the art it downloaded and puts back any art it replaced. Uninstall does the same.

## The manifest

`~/.config/htpc-suite/steam-games.toml`, placed from [`shared/suite/steam-games.toml`](../shared/suite/steam-games.toml) on first install. It ships pinned titles and art for a large library of games and a few apps such as Switchfin.

The suite writes to this file itself (art pins and [new games](#new-games)), so an updated manifest from the repo is merged into yours rather than skipped: entries and keys that changed in your copy keep your version, everything else takes the repo's, and entries only your copy has stay. The version last installed is kept in the suite's `config-base` folder to compare against.

```toml
[systems.gc]
category = "Nintendo GameCube"
linux = { exe = '"{home}/.local/bin/htpc-emu"', options = '--env=vblank_mode=0 org.DolphinEmu.dolphin-emu -b -e "{rom}"', flatpak = "org.DolphinEmu.dolphin-emu" }
windows = { exe = '"{exe:Dolphin.exe}"', options = '-b -e "{rom}"' }

[[game]]
title = "Shonen Jump's One Piece - Grand Adventure (USA)"
system = "gc"
rom = "Shonen Jump's One Piece - Grand Adventure (USA).iso"
appid = 3713964120
sgdb = 37986
art = { hero = 37661, icon = 5414, logo = 89320, long = 9545, tall = 355936 }
```

| Key | Meaning |
|---|---|
| `[systems.X]` | How to launch one system on each platform. `{rom}` is the linked game, `{home}` the home folder, `{exe:name.exe}` a Windows program found on the PATH or under Program Files. On Linux games start their emulator flatpak through `htpc-emu`, and `flatpak = "id"` skips the system's games when that flatpak isn't installed |
| `folder` | The roms subfolder when it isn't the system name (`wiiu/roms`) |
| `category` | The old style Steam category tag. Current Steam ignores it, so collections come from the system instead (above) |
| `[[game]]` | A game: its Steam `title`, `system`, `rom` file name inside the system folder, and `appid`. Windows uses the `appid` as it is. Linux makes its own id from it (`local_id` in `steam_games.py`), since Steam Remote Play merges in the shortcuts of another PC on the same account and a shared id lets that PC's shortcut take over this one. Shortcuts placed under the old shared ids move to the Linux ids, with their art, play time and Steam Input choice, at the next update. A shortcut you made yourself is never changed, so when it has the same name as one of the suite's, the suite's gets its collection after its name, as in "Wipeout 3 (Nintendo 3DS)", until yours is gone |
| `title_id` | For a 3DS game that is a `.cia` file on the share or installed into Azahar's storage, its 16 digit title ID. When it's installed, the ROM link timer links `rom` to the installed game on every machine that has it installed (the content with index 0 in its TMD), so it gets its shortcut there too. A newly linked one waits with the new games, so its shortcut goes in straight away with Steam closed, or from the tray app's **Add new games to Steam** button. Installed titles the manifest doesn't name aren't linked, which keeps homebrew tools out of Steam |
| `[[app]]` | A program shortcut with its own `linux` and `windows` launch lines. `flatpak = "id"` skips it when that flatpak isn't installed |
| `kind` | On an `[[app]]`, what [Set power state](boot-to-couch.md#set-power-state) counts it as: `media` (Switchfin) or `game`. An app without one never changes the power mode |
| `sgdb` | The SteamGridDB game ID |
| `art` | Pinned SteamGridDB image IDs per type: `tall` (portrait), `long` (wide), `hero`, `logo`, `icon` |

## Fixing a wrong title or art

1. Find the right game: `htpc-steam-games search "Pikmin 2"` prints SteamGridDB IDs and names.
2. Pin it: `htpc-steam-games fix "Pikmin 2 (USA)" ID` with the ID from the search. This sets `sgdb` and drops the old image pins.
3. Apply: `htpc-steam-games apply` (or switch the part off and on). The new art downloads and replaces the old.

To rename a game, change its `title` and apply. The app ID stays the same, so its playtime and layout follow.

`htpc-steam-games review` lists every entry next to the name of the SteamGridDB game it points at, least alike first, which is the quickest way to spot the wrong half.

Only 56 entries came with art pins, since SRM only records an image when one is picked by hand. On a fresh machine, entries without a `sgdb` ID get one looked up by title on first apply, and the pick is written into the manifest so it can be reviewed and fixed the same way.

## New games

When a game shows up on the shared folder, the ROM link timer links it and, with **Steam game shortcuts** on, pins it in the manifest as a new `[[game]]` entry: its title comes from the file name without tags like `(USA)`, and its app ID is the one Steam would give it. If a title is already taken (Luigi's Mansion on GameCube and on 3DS), the console's category is added to the new one.

* **Steam closed:** the shortcut is written straight away, with art when there's a SteamGridDB key.
* **Steam open:** writing shortcuts means closing Steam, which would interrupt someone playing. So the new games wait, the tray app shows a notification, and its window shows an **Add N new games to Steam** button. One click closes Steam, writes the shortcuts and art, and opens Big Picture again. `htpc-steam-games apply` does the same from a terminal.

An emulator you install after the shortcuts went in brings its console's games the same way. So does a game that couldn't get its shortcut earlier, because the shared folder was away, no one had signed in to Steam yet, or a write was cut off.

Titles and art come from the [shared game list](shared-roms.md#the-shared-game-list) when there is one, so every PC uses the same. A title or art you changed on this PC wins over it.

## Games without a shortcut

After writing shortcuts, the suite reads Steam's file again and says how many of them are there, then names each game that has none and why, such as an emulator that isn't installed or a link that's missing. **Manual scan** shows the same when there's nothing to add, and `htpc-steam-games check` lists it for every console.

**Games you delete in Steam stay deleted.** HTPC Suite asks once what to do with them: **Put back** writes their shortcuts again, and **Leave out** keeps them out of Steam on this PC without further messages. The choice is saved for each Steam account and applies to this PC only. Add a left out game later with **Manual scan**. `htpc-steam-games deleted`, `put-back` and `leave-out` do the same from a terminal.

**Find new games automatically**, under Steam game shortcuts in HTPC Suite, is on by default. Clear it and the timer still links new games but no longer adds them to Steam. **Manual scan** on the same line links any new games now, then lists every game without a Steam shortcut, all selected: new ones from the shared folder, and ones in the game list that aren't in Steam (for example after you removed them there). Clear any you don't want, or select **Clear all** and pick a few. **Add to Steam** writes the shortcuts and art of the selected games, and fills in the art of any suite shortcut that has no images at all, such as one added while there was no SteamGridDB key. Other shortcuts already in Steam are left as they are. When every game has a shortcut but some have no images, Manual scan fills those in straight away. A shortcut missing only some images, like a logo SteamGridDB doesn't have, doesn't count, so a scan doesn't close Steam each time for art that isn't there. The **Add N new games to Steam** button opens the same list. From a terminal, `htpc-steam-games missing` lists the games, `htpc-steam-games add "<title>" ...` adds them, and `htpc-steam-games add` alone fills in the art.

New entries are ordinary manifest entries, so `fix` and `review` work on them like on any other.

## New Steam accounts

Every Steam account keeps its own shortcuts, collections, art and controller layouts under `userdata/<account>`. When an account logs in on a machine for the first time after the shortcuts went in, it gets the same setup as the first one, rebuilt from the manifest and the shipped layouts rather than copied, so changes made by hand in the other account's Steam don't carry over. The art is the exception: each image is copied from an account that already has it, so a new account needs no SteamGridDB key or network.

* **Steam closed:** the ROM link timer sets the account up within 15 minutes.
* **Steam open:** the tray app shows a notification and an **Add the games to the new Steam account** button, which works like the new games button. `htpc-steam-games new-accounts` lists the accounts waiting.

Steam makes an account's cloud storage file (where collections live) and `localconfig.vdf` (where the Steam Input choices live) after its first login. If either isn't there yet, the shortcuts and art still go in, and the collections or Steam Input choices are added on a later run of the timer once Steam has made the file.

## The SteamGridDB key

Art downloads need a free API key from [steamgriddb.com/profile/preferences/api](https://www.steamgriddb.com/profile/preferences/api). Give it once with `--sgdb-key KEY` (`-SgdbKey KEY` on Windows), or paste it when the tray app asks. It's saved in `~/.config/htpc-suite/steamgriddb.key`, readable only by you, and never goes in the repo. Without a key, shortcuts are still written and art already on the machine is used. The same goes for a key SteamGridDB turns down (HTTP 401, as when the key was regenerated on the site): the shortcuts still go in, the tray app shows a notification once, and its status asks for a new key until a different one is saved.

Use of SteamGridDB art is subject to SteamGridDB's terms and each artist's rights. The suite stores image IDs, not the images themselves.
