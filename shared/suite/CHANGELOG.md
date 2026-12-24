# Changelog

What changed in HTPC Suite, newest first. Versions before 0.6.0 were numbered afterward, and each one names the commit it matches.

## Version 0.8.0

In testing on the `nightly` branch. The date and commit are added when it's released.

### New

* **Sync progress and reminders.** Turn on **Show sync notifications** under save sync to see save sync and game downloads as notifications, with how much is done, the speed and the time left, and **Pause downloads**. The suite also reminds you after startup, and then daily, about games whose saves aren't on the shared folder yet, says over a game when its newest save may be missing, and tells you when the shared folder is away and when everything is synced again. **Show sync status** lists the games that aren't synced. On Linux, shutdown and sleep wait a few seconds while a save copies. On Windows the notifications show only as a job starts and ends.
* **Saves go to the shared folder first.** Save sync now goes ahead of game copies on the shared folder, and a game you just started copies ahead of the games chosen in **Choose games to keep**. Between two copies of the same kind, the newest goes first. A copy that has to wait keeps going slowly and speeds up again as soon as the other one ends, so a game copy no longer holds a save back for minutes after you close the game.
* **A starting game goes first on the shared folder.** For its first minute, a game you start slows the copies already running, so it doesn't wait behind the copy of the game you played before.
* **Your saves are there for the first game.** On a newly set up PC, saves start coming in as soon as **Save sync** is on, and a game you start gets its own first, so there's no need for **Sync all saves**. If they can't arrive in time, the game waits and a message says when to start it again. When the shared folder can't be reached, you can choose to play anyway.
* **Tailscale at startup.** On Linux, a new checkbox under **System** connects Tailscale whenever the PC starts, so a shared folder reached through it is there after a restart. It's optional and off until you turn it on.
* **Save this PC's setup.** `htpc-suite --save-profile` writes the parts you have on, their details and your choices as a setup profile, so a reinstall or a new PC sets itself up the same way. The shared folder's password isn't readable once it's saved, so you add it to `credentials.toml` yourself.
* **Shared game list.** All your PCs now follow one list of games on the shared folder, with the same titles and art. **Update shared game list**, under **Steam game shortcuts**, finds every game and save there in about 10 seconds. Run it on one PC after you add, replace or delete games.
* **3DS games in `.cia` files.** Games that are only `.cia` files on the shared folder now start straight from it and are added to Steam, with nothing to install. Before, you had to install each one in Azahar yourself. Encrypted files are named and left out, since Azahar can't run them. Updates and DLC still have to be installed.

### Changed

* **Shorter descriptions.** Each part in the HTPC Suite window and HTPC Settings now has at most two short sentences instead of a paragraph.
* **One Update now for everything.** When updates are found, the HTPC Suite window shows one **Update now** button instead of one for programs and another for the suite. There, in the tray menu and in HTPC Settings, it checks once more and installs everything in one go: HTPC Suite, its add-ons and its programs.
* **Sharper 3D games on NVIDIA cards.** On Windows with an NVIDIA card, Dolphin, PCSX2, melonDS and Azahar now draw games at twice the console's resolution, so they look much less blocky on a TV. A resolution you chose in an emulator stays.
* **Missing games are named.** After writing shortcuts, HTPC Suite counts the ones that are really in Steam and names every game without one, with the reason. Before, it reported how many it planned to write. **Manual scan** shows the same.
* **You decide about games deleted in Steam.** HTPC Suite asks once whether to put them back or leave them out on this PC, instead of reporting them as missing again and again.
* **Game files that can't be added are pointed out.** When the shared folder has a game file that can't get a Steam shortcut, such as an encrypted `.cia`, HTPC Suite warns once and keeps a button in its window that names the file and what's wrong with it.
* **Azahar keeps its debug symbols.** The suite's Azahar is a larger download, so when it crashes, the crash report names the function and line in Azahar's code instead of only an address.
* **Sound on the phone.** The phone bottom screen's stream now carries the game's sound. Turn on **Play sound on this phone** in Moonlight HTPC's settings to hear or record it there. The TV keeps playing it while **Play audio on PC** is on.
* **Decky Loader is removed.** An update now uninstalls Decky Loader with its plugins and settings, and turns off the Steam remote debugging it needed. HTPC Settings, opened from Steam, does what the suite's panel did.
* **Supported Linux systems.** The guide and the docs now list Bazzite and Fedora with KDE Plasma only. The `htpc-suite.deb` package is still published.

### Fixed

* **Updates no longer fail on a PC with fingerprint sign in.** When sudo asked for a fingerprint before the password, the update stopped at **Refreshing the parts that are turned on** with "the password prompt for system changes was canceled or failed", even though the password was right.
* **Copies no longer stay slow on Windows.** If one copy from the shared folder ended just as another checked on it, the other could keep going at a crawl for hours, and save sync could end with an error.
* **Your saves no longer stop syncing after an interrupted sync.** If a save sync was cut off right after it sent or brought in a save, such as when the PC shut down or a game started, HTPC Suite could mistake this PC's own save for one from another PC. It then asked which to keep, and stopped syncing that save until you chose. A choice it already asks for stays until you make it.
* **3DS games take the controller again on Windows.** After an update gave the suite's Azahar its own settings, Azahar replaced the controller buttons with keyboard keys the first time it closed, so the controller did nothing in 3DS games. The suite's controller setup now stays, and the next update puts it back on PCs where it was lost.
* **HTPC Suite stays open after an update.** On Linux, once an update from Steam had restarted HTPC Suite, the next update closed it about 45 seconds after installing, and its icon was gone until you opened it again.
* **The password keyboard shows what it types.** On Linux, the full screen password window now has a text cursor, and the number and symbol keys show only their shifted character, larger, while Shift is on. The keys also follow Shift and Caps Lock on a real keyboard, and show when Caps Lock was already on.
* **Steam collections work on Linux and Windows together.** With one Steam account on both, a PC could send up a collection without the other PC's games, so they dropped out of it there. Each collection now holds every game for both.
* **No more Controller Conflict from the suite's layouts.** With one Steam account on several PCs, each PC saved the suite's controller layouts in a slightly different form, so Steam could stop a game's start and ask which one to keep. Every PC now saves them the same way.
* **Every game found gets its shortcut.** A game found while the suite was adding other games to Steam could be left without one.
* **PlayStation 2 games find a BIOS added later.** On Windows, a BIOS folder on a shared folder connected after **Emulator settings** was turned on wasn't used. The suite now offers an update for **Emulator settings** that sets it.
* **Wii games get Steam shortcuts.** They were linked from the shared folder but never added to Steam, and nothing said so.
* **No more false "Put the games back in their Steam collections".** With Steam open, the suite read Steam's collections from a file Steam hadn't updated yet and asked to put back games that Steam still showed in their collections. It now checks only while Steam is closed.
* **Kirby's Epic Yarn has the right controls.** It gets a Wii Remote held sideways, for two players: move with the directional pad or left stick, jump with A, use yarn with B, and shake with Y.
* **The "can't be added to Steam" button can be dismissed.** Selecting it shows why and then hides it, until a game file fails again.
* **The password window keeps asking.** On Linux, three wrong passwords closed the window and the change failed. It now asks again until the password is right or you cancel. The first **Cancel** or B clears what you typed, and the second closes the window, so one stray press no longer stops an install.
* **HTPC Settings no longer counts itself as an open game.** Adding games, downloading art, and turning **Steam game shortcuts** or **Steam Remote Play off** on or off from HTPC Settings failed with "a game is open" when Steam had started it. HTPC Settings now closes, the change runs, and Steam comes back in Big Picture.
* **Steam stays open after an update from HTPC Settings.** On Linux, the Steam that the update started again could close right away.
* **3DS models stay whole on some Intel graphics.** On Linux PCs with Intel Ice Lake, Elkhart Lake or Jasper Lake graphics, pieces of models could flicker in and out in Azahar, such as the trees on The Denpa Men's title screen.
* **No more missing games in Steam.** Games no longer stay without a shortcut because the shared folder was away during setup, no one had signed in to Steam yet, their emulator came later, Flatpak didn't answer, or the write was cut off. They're added as soon as that's solved.
* **Collections stay complete.** Games keep their place in their Steam collection while their emulator is missing.
* **A replaced game file doesn't make a second game.** It keeps the game's title, art, play time and saves.
* **Azahar no longer crashes as it starts.** Azahar sometimes closed within a second of starting a 3DS game, with `malloc(): unaligned fastbin chunk detected`. Two of its threads read the list of connected controllers at the same moment, and the SDL in its runtime frees that list each time it's read. Azahar `2127.1.1-htpc7` reads it from one thread only.
* **A game's save comes down before it starts.** The check before a game now reads the shared folder about 7 times faster and checks the newest saves first, so a save made on another PC moments ago reaches this one in time. Before, a far shared folder could use up the check's time before it got to the game's save.
* **Only the game's own saves are checked before it starts.** Each Steam account keeps an index of each game's save files on the shared folder, learned when the game closes, so the check before a game you've played since this update reads only its saves.
* **L3+R3 closes games with a Switch controller on Windows.** Once Steam or the motion server switched a Switch Pro Controller or Joy-Con to its full reports, the L3+R3 helper no longer saw the sticks pressed.
* **Turning on several emulators at once works.** Programs now install one after another. Installing them all at the same moment could break a runtime that two of them share, which made melonDS and Azahar fail to install on Linux. A program waiting its turn says **Waiting to install...** on its button.
* **Azahar is the patched build from the start.** On Linux, turning on Azahar installed the plain build, and the suite's patched one only came with the next suite update.
* **Azahar uninstalls again.** On Linux, Flatpak refused to uninstall Azahar once the plain and patched copies were both there, which also stopped the whole suite from uninstalling. The uninstall runs the version you have, so update the suite before removing it.
* **Parts wait for other installs.** When another program is installing system packages, a part that needs some waits for up to 10 minutes instead of failing at once. The same goes for a Windows program that winget can't install yet because another installation is running.
* **A setup profile finishes the job.** `htpc-suite --provision` waits for the game links before it adds the Steam shortcuts, and tries a part that failed once more.
* **Every console's games reach Steam.** Turning on **Steam game shortcuts** now also adds the linked games the suite's own list doesn't know, and when you install an emulator after that, its console's games are added like new games are.
* **A busy shared folder no longer stops a game from starting.** When the shared folder is too busy to answer within 8 seconds, the game starts anyway instead of saying the game file can't be reached.
* **A wrong share file password says so.** About 1 in 256 wrong passwords made HTPC Suite say the file wasn't a share file. It now always says the password is wrong.

## Version 0.7.0

Released 2026-12-21, from commit 6574512.

### New

* **Stop sharing your games.** The setup guide has a share uninstaller for the PC with the games. It turns the share off and puts back every setting the share setup changed, and your games stay.
* **Install HTPC Suite like other apps.** Windows gets `htpc-suite-setup.exe`, which installs with no administrator rights and lists HTPC Suite in Settings under Apps, where it uninstalls. Fedora and Linux Mint get `htpc-suite.rpm` and `htpc-suite.deb`, which add **HTPC Suite setup** to the app menu with an **Uninstall HTPC Suite** action. Bazzite keeps `htpc-suite-setup.run`. The packages carry the suite's own Python, so installing downloads nothing, and they add the signed HTPC Suite apt or dnf repository, so Update Manager, Discover or `dnf upgrade` keep them up to date. Stable releases are offered to winget too.
* **Package updates reach the suite at once.** When `apt` or `dnf` updates the HTPC Suite package, each signed in user's HTPC Suite checks for updates right away and offers **Update now**, instead of at its next check hours later. Running **HTPC Suite setup** again no longer puts back an older build when the suite has already updated itself past the package. On Windows, a `winget upgrade` already updates the suite, and a failed one no longer waits on a message box.
* **Updates come from signed builds.** The suite now updates from builds published for each channel, Nightly every evening and Stable with each release, and checks each one's signature before installing it. No PC needs Git anymore, and an update that fails goes back to the build before it. A PC installed from a git checkout still updates from it.
* **The phone's microphone in DS games on Windows.** The suite's melonDS on Windows is now a patched build that hears the phone's microphone while a game streams to it, with no microphone driver, as Azahar already does. It also no longer crashes when closed.
* **The phone's front camera for the Wii U GamePad on Windows.** While a game streams to the phone, the GamePad's camera shows the phone's front camera, as it's a selfie camera too. The suite's Cemu is now `2.6-htpc2`, which also keeps asking for the phone's motion, so motion works when the phone connects after the game starts.
* **The phone's microphone for the Wii U GamePad.** While a game streams to the phone, the GamePad hears the phone's microphone, unless you chose a microphone in Cemu. On Linux, Cemu uses the microphone Sunshine already makes, and on Windows the suite's Cemu is now a patched build that reads it from Sunshine.
* **Motion controls on Windows.** The gyro of a Switch Pro, Joy-Con, DualShock 4 or DualSense pad now reaches Azahar and Cemu on Windows too, through the suite's own motion server. It starts when you sign in, and makes way while a game shows its bottom screen on a phone.
* **Automatic sign in on Windows.** It works with local, Microsoft and domain accounts. The password is checked first and kept as a protected Windows secret, and Windows Hello only sign in is turned off while it's on.
* **Game streaming cache on Windows.** A game starts from the shared folder at once and copies to this PC while you play, then runs from disk, so a dropped network pauses it instead of stopping it. It works as on Linux, through WinFsp, a free file system driver the suite installs when you turn the cache on. It replaces **Keep games on this PC**: games it kept move into the cache when you turn the cache on, and stay linked until then.
* **Turning off the shared ROM folder setup asks first.** Turning off Shared ROM folder, ROM library links, Steam game shortcuts or Game streaming cache now says what stops working and waits for you to confirm, with **Keep it on** selected.
* **Turn off the pairing QR code.** **Show the pairing QR code when a game starts**, under Phone bottom screen, stops the popup once your phones are paired. **Pair a phone** still works.
* **Sunshine has its own row under Programs.** It installs and removes the suite's own Sunshine apart from Phone bottom screen, which turns it on when needed. Turning Phone bottom screen off leaves Sunshine installed, and on Windows it now turns the phone screen off without removing Sunshine.
* **See which parts turn on with nothing to fill in.** Parts that are off and ask no questions when turned on are tinted green, with a "Ready to turn on" line.
* **Share your games in one step.** `share-setup.sh` on Linux and `share-setup.ps1` on Windows share a games folder for the other PCs: a share account that can only read the games and change the `Saves` and `HTPC Suite` folders, the console folders, a firewall rule for the home network and Tailscale, and Tailscale itself. They write `htpc-share.zip`, locked with a short password, and **Use a share file** in the Shared ROM folder form fills in everything from it. `--undo` (`-Undo` on Windows) takes it all back.
* **Type the password with a controller.** When the suite needs to change system files on Linux, it asks for the password in a full screen keyboard laid out like Steam's, with A typing the selected key, X deleting, Y adding a space, L2 for Shift, L3 for Caps, R2 for Enter and B to cancel. Without it installed the system password prompt is used as before.
* **Install without a GitHub account.** The Linux single file installer and the new Windows `setup.ps1` download the suite into its own folder and update it from there, with no GitHub sign in. A Windows PC without Git gets the suite's own MinGit.
* **Add-ons.** Optional extras can live outside the suite and still get parts, Steam shortcuts and updates in it.
* **The window fits any width.** Buttons and checkboxes stay along the right border, and the descriptions wrap beside them. HTPC Settings on the TV has the same layout, and the selected button no longer hides under the footer.
* **Show both screens on the phone** on the Phone bottom screen row puts both screens of a DS or 3DS game on the phone, stacked in portrait, for games played by touch like Miitopia and Kirby Mass Attack. The TV shows the hybrid layout (a large top screen beside a small bottom one) and the laptop panel stays off. **Choose screens for each game** sets single games to both screens or the bottom screen, and the Steam panel has the same choice for the game that's running. It needs **Moonlight HTPC**, the suite's own Moonlight for Android, which streams upright when a game shows both screens and in landscape otherwise, checks for its own updates, and installs beside the official Moonlight.
* **Pair a phone by QR code.** A DS or 3DS game shows a QR code over the TV; scanning it with the phone's camera pairs Moonlight HTPC, after checking it's this PC, and the code closes when the phone connects. A phone without Moonlight HTPC gets its install page instead.
* **Touch games show both screens on the phone** without being set one by one. A list of games played by touch, such as Kirby Mass Attack, Brain Age and Miitopia, or by tilting the phone, such as Kirby: Triple Deluxe, lives on the game share, so every PC and Steam account shares it, and **Choose screens for each game** marks those games. A game's own choice still wins.
* **Open Sunshine page** on the Phone bottom screen row opens the suite's Sunshine signed in, for its settings and paired phones.
* **A WiFi network for the phone.** While a downloaded DS, 3DS or Wii U game shows its bottom screen on the phone, the PC runs its own WiFi network for it, so the stream no longer goes through the router, which made the video stall while you touched the screen. Moonlight HTPC joins it when you select the PC. A phone that's already paired learns the network by itself, with no new QR code. Turn it off with **Use a WiFi network for the phone**.
* **The phone's microphone and cameras in games.** With the phone as the bottom screen, 3DS games can use its microphone and cameras on Linux and Windows, and DS games can hear its microphone on Linux. Moonlight HTPC asks for the microphone and camera the first time it opens, and **Send the phone's microphone** and **Send the phone's cameras** in its settings turn them on or off later. A camera is on only while a game uses it, and a microphone or camera you chose in the emulator stays. The PC needs no camera driver.
* **The patched Azahar on Windows.** Windows gets the same Azahar fixes and features as Linux. A new install brings the saves from an Azahar you already have, but no longer its settings. DS and 3DS games use the hybrid layout, as on Linux.
* **The Denpa Men finds Denpa Men.** The Antenna Tower looks for wireless networks around the console, which Azahar never answered. The patched Azahar now makes up networks that change every 5 minutes, without reading the PC's real ones.
* **Phone bottom screen on Windows.** On a PC with a second screen, a DS, 3DS or Wii U game streams the bottom screen from that screen to Moonlight HTPC on the phone, touch included, with the same QR code to pair and **Open Sunshine page**. Tilting the phone moves 3DS and Wii U games that use motion.
* **Phone screen on a Windows PC with one screen.** A DS, 3DS or Wii U game now shows the QR code with no second screen connected. The bottom screen goes on a virtual screen that only the phone shows, as on Linux, and goes away with the game. Without the virtual screen, the phone shows the PC's own screen, touch included. 3DS games can use the phone's motion, cameras and microphone either way.
* **Both screens on the phone on Windows.** **Show both screens on the phone**, **Choose screens for each game** and the touch games list work on Windows too. They need the virtual screen.
* **The laptop screen beside a TV on Windows.** With a TV connected and the lid open, a DS, 3DS or Wii U game shows its bottom screen on the laptop, and the phone shows it too. The laptop screen turns on for the game and your screens go back to how they were afterward. **Lower laptop screen to 1024x768** works on Windows now.
* **Any display scale for DS, 3DS and Wii U games.** The bottom screen now sits right beside the TV at every resolution and scale, such as 1080p at 150% or 4K at 100%.
* **Screen stays on works on Windows.** The TV no longer dims or turns off while the controller is the only thing in use and the PC is plugged in. Turning it off brings back the timeouts you had.
* **Turn the virtual screen on or off.** **Use a virtual screen when this PC has one screen**, under Sunshine, is on by default on Linux and Windows. On Windows it installs a display driver made for the suite, so Windows asks for administrator rights once, and turning it off removes the driver.
* **See when a part was turned on or off.** **Where things are** opens a log of each change, with the time, the window it came from and any error.
* **Pause update checks.** A new checkbox beside the update channel, in the suite window and in HTPC Settings, stops HTPC Suite from looking for updates by itself and telling you about them. **Check for updates** still looks when you select it.
* **Game Boy and Game Boy Color games.** Games in a `Game Boy` folder on the share (`.gb` and `.gbc`) get Steam shortcuts and play in RetroArch's mGBA core with the console's bezel beside the picture. Super Game Boy games keep their colors without the Super Game Boy border.
* **HTPC Settings in Steam.** The Update HTPC Suite shortcut is now **HTPC Settings**, a full screen window in the style of Big Picture's settings that holds every part and setting of the suite and works with a controller: the D-pad or left stick moves, A selects, B goes back, and LB and RB change pages. **Update now** on its Updates page installs updates as before. Its Accessibility page sets the text size, high contrast, reduced motion and sound effects, and the text is sized for reading from across the room. The shortcut has its own art in the library.
* **Set up a PC from a profile.** List the parts to turn on and their details in `provision.toml`, with the passwords in a `credentials.toml` only you can read, and a first install sets the PC up with nothing typed in. `htpc-suite --provision` runs it later too.

### Changed

* Hints are a short phrase now. Settings that need more have a ? button that shows the rest.
* **The Wii U GamePad fills its screen.** The GamePad screen is 16:9, so a Wii U game now gets a 1920x1080 virtual screen or the laptop screen at its full resolution, instead of 1024x768 with black bars on every side. DS and 3DS games keep 1024x768.
* **Faster over a slow network.** Requests to the shared folder and SteamGridDB now overlap instead of waiting in line. On a test PC, save sync's look at the share before and after each game went from 33 seconds to about 1, turning the game streaming cache on relinked 141 games in 7 seconds instead of about 90, and Steam art downloads four games at a time, waiting when SteamGridDB asks it to slow down.
* **The suite no longer needs EmuDeck on Linux.** The EmuDeck and EmuDeck couch fixes rows are gone. The suite now makes the `~/Emulation` folders itself and downloads the RetroArch cores and console bezels its games use, and the couch fixes (controller layouts, save sync and the phone bottom screen) run with every game from a Steam shortcut. An update takes away the hook an older suite added to EmuDeck's settings. EmuDeck itself stays installed for anyone who uses it.
* **Panel in Steam and Decky Loader are gone from the suite.** HTPC Settings, opened from Steam, has everything the panel did. An update removes the panel where the suite placed it. Decky Loader itself stays installed, since the suite can't tell whether it put it there.
* **Manual scan fills in missing art.** Games whose Steam shortcut has no images at all get their art from SteamGridDB along with the games you add, or on their own when there's nothing new to add.
* In a dialog with a long list, RB jumps to the buttons under it and LB back to the top, so you don't press Down through every row. **Review missing games** has **Select all**, and the save conflict chooser puts **Keep all from this PC** and **Use all shared copies** at the top and asks before either one.
* **Add games to Steam** starts with every game selected, so you clear only the ones you don't want instead of selecting each one. **Clear all** replaces **Select all**.
* The shared ROM folder setup shows an example in each box and checks the details before it closes, so a mistake shows right there with what you typed kept. You can paste a whole path like `\\mynas\ROMs` into the first box. On Windows it offers to turn on Developer Mode first, before you fill anything in.
* The shared ROM folder setup signs in to the folder before it saves anything, and says whether the server, the share name or the user name and password was the problem. The server box lists the PCs on your Tailscale network that are on.
* **Sunshine does the phone's setup itself.** The suite's Sunshine now makes the pairing QR code and answers the phone that scans it, replaces an older pairing of the same phone, keeps its touchscreen on the bottom screen, makes the Phone microphone on Linux, finds the PC's video drivers and sends a tall screen in portrait. Sunshine's own page shows the pairing code too. On Linux the phone's motion now comes straight from Sunshine, as on Windows, and the controller motion server pauses while a game streams to the phone. The phone's WiFi network now runs through `sunshine-hotspot`, which sunshine-htpc ships, so Sunshine can run it without the suite too.
* Hold A, B, X and Y on a controller for 4 seconds to hide the pairing QR code, and hold them again to bring it back, even after a phone connected or the code closed by itself. A ring fills as you hold.
* A **Set up this PC** checklist at the top of the window shows which of the first setup steps are done, each linked to its part. It goes away once they all are.
* When a part can't be turned on, the window shows the lines that led up to the error, not only the last one.
* Installs and updates add outside packages only for the parts that use them. Windows no longer installs the virtual test controller's Python package unless **Virtual test controller** is on, and a new Linux install no longer adds cifs-utils, FUSE, xdotool and jq up front: each part installs its own tools when it's turned on.

### Fixed
* **The suite's emulators no longer start with your settings on Windows.** Like Azahar, a new install of Dolphin, melonDS, PCSX2, Cemu or RetroArch brings the saves, system files and cheats from the copy you already have, but not its settings or controller setups. Copies set up by an older version have those settings removed once and start from the suite's own, with every save kept.
- Update checks no longer fail with 404 on a PC installed from the Nightly packages or installer. A build now follows the channel it was built for until you choose one in Settings, and **Update channel** dims a channel with no release yet and says so when you select it.
- Wii U games show their picture on Windows PCs with Intel graphics. The suite now sets Cemu to Vulkan, since OpenGL showed wrong colors or a white or blue screen there. Your own renderer comes back if you turn the suite's emulator settings off.
- HTPC Settings opens straight to its full screen window on Windows. Before, small empty windows flashed up for several seconds first.
- Shared ROM folder can be turned on again after you turn it off on Windows. Before, its switch stayed selected and dimmed, and nothing happened until the suite restarted.
- The suite window finds which parts are on faster, since it checks them all at once. A check that takes 5 seconds or more is written to the parts log, and a stuck check stops after a time limit and says so.
- Shared ROM folder stays on when new details fail on Windows. Entering details that the server refuses no longer removes a share that was working.
- A console collection in Steam that lost its games, as when Steam Cloud brings down an empty copy from another PC, gets them back. The suite fills it again the next time it runs with Steam closed, and while Steam is open the suite window and the Status page of HTPC Settings show **Put the games back in their Steam collections**. Games you took out yourself stay out.
- After a game moves on the shared folder, Remove links clears the old link for good. Before, a link scan running at the same time could bring the removed game back, and the suite window kept asking.
- Select + X on a controller swaps the DS screens in melonDS every time. Before, melonDS listened for a different key than the Steam layout sends.
- L3 + R3 closes the game even after the Windows key opens Plasma's menu.
- On Linux PCs with AMD graphics, Pokémon Omega Ruby no longer shows flickering black patches on its characters and Pokémon.
- Deleting or renaming a game no longer turns off Steam game shortcuts.
- An update follows the repo even after its history was rewritten, and keeps any local commits in a branch on that PC instead of uploading them.
- Games that were waiting for Steam to close get their images when a suite update adds them. Before, they showed up in Steam without any.
- The taskbar no longer covers the DS, 3DS or GamePad bottom screen.
- Tapping the phone's bottom screen no longer makes the start menu and taskbar open there.
- On Linux, the phone's WiFi network no longer takes over the PC's own WiFi connection at startup. Restart the PC once after the update.

* Long save names in the save conflict chooser wrap, so each save's buttons stay on screen. The dropdowns in **Choose screens for each game** and **Choose what each app counts as** show their whole choice, and the save sync log is readable inside HTPC Settings.
* L3 + R3 on an emulator's bottom screen window closes the whole emulator, not only that window, also when both screens are the same size. On Windows, melonDS no longer crashes on that close.
* On Windows, when an administrator prompt is canceled or nobody answers it, the part now shows an error instead of saying it was updated.
* A game showing both screens on the phone no longer puts the virtual bottom screen on top of the TV, and the TV stays the main screen, so the QR code and the taskbar stay on it. Such games also start faster.
* The emulator window rules match Azahar and melonDS again, so their windows go to the right screens.
* Wii U games open Cemu's GamePad view in its own window for the bottom screen.
* The save sync before a game stops on time even on a slow share, so the game starts sooner.
* Uninstalling the suite no longer deletes your saves. Emulator saves on Windows and the save sync backups on both platforms are copied to an **HTPC Suite saves** folder in Documents first. If a part can't be put back, the uninstall now stops before removing anything, so running it again can still restore your settings.
* On Linux, turning off **Emulator settings** waits until no emulator is open, and keeps a copy of the suite's emulator settings, your own changes included, in `settings-backups`. Uninstalling copies it to Documents too.
* On Windows, the phone joined the PC's WiFi network but got no answer, since Windows Firewall blocked Sunshine there. Turning on **Use a WiFi network for the phone** now adds a firewall rule for that network only, which asks for administrator permission once, and turning it off removes the rule. On a PC that already had it on, select it again once.
* The phone showed only black: the suite's Sunshine couldn't find the PC's video drivers and fell back to an encoder whose stream phones couldn't show. It now uses the PC's drivers.
* Pairing the same phone again left a second entry that Sunshine refused to stream to, and a failed pairing could block the next one. The older entry is now dropped, and the QR code keeps answering until it closes.
* The QR code could start a second Sunshine before the game's was up. It now waits for the game's.
* With another Sunshine running, like the Flatpak one, the phone couldn't connect and nothing said why. The QR code and Open Sunshine page now say to close it.

## Version 0.6.0

Never released on its own. Its changes went out in version 0.7.0.

### New

* **Set power state** in the System group sets the PC's power state while gaming, while watching Switchfin, and while idle, each from the states the PC has, or holds one state all the time. While gaming counts the games HTPC Suite added, and Steam store games too when **Include Steam games** is ticked. Don't change leaves the PC's own state, which also comes back when the part is turned off. **Choose apps** marks any Steam app or shortcut, including ones you added yourself, as a game, media or neither.
* The suite keeps its own copies of programs, so it leaves the ones already on the PC alone. Windows gets portable emulators, Switchfin, Brave and AntiMicroX. Linux gets its own Flatpak installation and emulator settings profile.
* Starting a game that's gone from the shared folder now offers to remove or keep its link.
* A failed update now goes back to the previous version automatically and isn't offered again.
* Stable releases can be signed, and an update that isn't signed by a trusted key isn't installed.
* Each save keeps its five newest backups, however old they are.
* Stable and Nightly update channels. Stable is the default and gets tested releases, and Nightly gets every change as soon as it's merged.
* A changelog, opened with the **What's new** button in the suite window.
* An **Apps** collection in the Steam library holds Switchfin, Update HTPC Suite and the other apps the suite adds, next to the console collections.
* The Update HTPC Suite window has buttons you can select with a controller, and **Cancel** stops an update before it installs anything else.
* The **Update HTPC Suite** shortcut in Steam works on Linux too, so updates install from Big Picture with the controller on every PC.
* The app's text follows the Microsoft Writing Style Guide. Some names change, including **Close HTPC Suite**, **L3 + R3 close** and **Automatic sign in**.

### Changed

* On Linux, **Phone bottom screen** streams the bottom screen to Moonlight on the phone instead of VNC, so touch games keep up, taps land where you touch and no pointer shows. Turning it on installs the suite's own Sunshine, already set up, with nothing to change on its page. In Moonlight, add the PC by its address, pair it with **Pair a phone** on the Phone bottom screen row, and turn off **Use touchscreen as a trackpad**. A phone already paired with a Flatpak Sunshine stays paired. The update removes the VNC setup: the `vnc-box` distrobox the suite made, the VNC password and its scripts.
* On Linux, the patched Azahar is checked by its signature, so a newer Azahar build doesn't ask for your password.
* On Linux, the patched Azahar installs without signing in to GitHub. Before, a PC that wasn't signed in with the GitHub CLI kept Flathub's Azahar.

### Fixed

* **Steam collections now reach Steam Cloud.** Steam uploads only the changes it has marked, and the suite now marks its collections, so a PC that rebuilds them from the cloud no longer loses them. A collection Steam lost entirely now counts as lost too, so the suite puts it back.
* A game closed with Steam's **Exit game** now syncs its saves as soon as the emulator closes, instead of waiting for the next background sync.
* The phone bottom screen showed only black on PCs with AMD graphics: the suite's Sunshine couldn't find the PC's video drivers and fell back to an encoder whose stream phones couldn't show. It now uses the PC's drivers.
* Power saving now works in the PC's first minute after it starts. Before, the suite waited a minute before it knew how to switch.
* On Linux, turning off **Use the phone** in the Steam panel stays off after a suite update. Before, an update turned it back on.
* On Linux, 3DS games no longer crackle when the PC briefly falls behind. Azahar 2127 turned audio stretching off by default; the patched Azahar turns it back on.
* A save conflict you choose while a save sync is running stays chosen. Before, the sync brought the conflict back when it ended, and choosing again showed **Couldn't change that save** every time. Choosing now waits a moment for a running sync and asks you to try again when it ends, and a conflict left behind that way resolves.
* The suite's own Cemu on Windows keeps its Wii U saves and games in its own folder. Before, it kept using the folder of the Cemu that was on the PC before, and so did save sync.
* Cemu settings with a Windows folder in them no longer stop the Emulator settings part from turning on or off.
* An update that fails and goes back to the previous version now shows a banner over Big Picture, and on Linux a notification too. Before, the only sign was the suite's status text, so a failed update could go unnoticed while the suite stayed on the older version.
* On Linux, the laptop panel turns off after a DS or 3DS game that you close with the X on its shortcut in Steam. Before, Steam could end the game before the launcher put the screens back, which left the panel on with nothing on it.
* On Linux, an update that stops because the password wasn't entered, or because the PC needs a restart after a system upgrade, goes back and is offered again, and the banner says what to do. Before, it was treated as a broken version and not offered again until a newer one came out.
* Azahar no longer crashes on Linux when the mouse moves as a game closes.
* On Linux, a screen layout you chose in Azahar's own settings comes back correctly after a 3DS game with the bottom screen on the phone, with Azahar 2127 and later.
* On Linux, closing Azahar's bottom screen window closes Azahar. Before, it only stopped the game and left Azahar's game list open, which could happen when typing through the phone screen had focused that window.
* 3DS games installed into Azahar's storage, such as Pokémon Blue, get their links and Steam shortcuts on every PC that has them installed. Before, only the laptop had them, through links made by hand.
* A 3DS or DS game turns off mirroring between the TV and the laptop panel, so the bottom screen gets the panel instead of trying to go full screen over and over.
* An update adds the apps a new version brings to Steam, like the Update HTPC Suite shortcut, instead of waiting for **Add games to Steam**.
* On Linux, Switchfin gets its own controller layout from Steam, so the controller no longer moves the mouse in Steam while you browse.
* Steam no longer stops a game behind a Controller Conflict prompt after a suite update, since unchanged shortcuts and layouts aren't written again.
* Saves and settings are flushed to disk when written, so a power cut can't leave a damaged file.
* Decky Loader is checked against its expected SHA-256 before it's installed.
* Game links are removed only after you confirm it, and their saves and Steam details are backed up first.
* Updates started from Steam finish properly and end their Steam session.
* Cemu installs correctly from its zip release.
* A false controller banner no longer appears.
* Screens reset after games, and patched Azahar starts correctly.
* One stuck X11 connection no longer freezes the others in the relay.
* PCSX2 closes on Linux without a shutdown prompt.
* The suite finds the real Documents folder on Windows when it has been moved.
* PS2 memory cards that hold saves are kept out of automatic conversion.
* Share sleep options stay on fstab mounts, and save sync gathers RetroArch core saves.

## Version 0.5.1

November 29, 2026, commit `2b83c5f`.

### New

* **Shared ROM folder** shows its server, share name and user name while it's on. The password stays hidden.
* **Add games to Steam** has a **Select all** button.

### Fixed

* Kept games no longer freeze when the shared folder stops answering.
* A shared folder that fails during a scan no longer removes game links.

## Version 0.5.0

November 21, 2026, commit `d65d9b5`.

* Adds console bezels with a region choice and an off switch. These are untested on Windows.
* Windows runs on the suite's own pinned Python.

## Version 0.4.0

November 19, 2026, commit `acccc6b`.

* Linux runs on the suite's own pinned Python, so an OS Python upgrade can't break the tray app.
* Banners close with the controller and appear over full screen windows on KDE Wayland.
* Adds **Where things are**, which lists the suite's folders and logs.
* Updates install a missing program that a part that's turned on needs.
* Tray part toggles are grouped into submenus.
* A lost ROM share no longer hangs a game launch, and saves sync when it returns.
* The Azahar bottom screen stays on the phone.

## Version 0.3.0

November 16, 2026, commit `faa5a71`.

* The laptop no longer hangs at sleep with the shared ROM folder mounted.
* Linux games start in seconds by syncing only that emulator's saves first.
* The Steam session ends as soon as a Linux game closes.
* Adds a manual game scan, a switch for automatic game detection, and a choice of which games get Steam shortcuts.
* Adds tentative GNOME GDM support to automatic sign in.
* L3 + R3 closes DS and 3DS games reliably, and the laptop panel turns off after a game.
* Linux Steam shortcuts have their own ids, so another PC's shortcuts can't take them over.

## Version 0.2.0

November 5, 2026, commit `b0ffd2e`.

* Updates can be installed from Steam with a controller, with update notices over Big Picture on Windows.
* Programs an update changes restart while open, through Steam when Steam started them.
* The password is asked for once per setup instead of at every system step.
* The shared ROM folder reconnects by itself, and says so when a game's file is missing.
* Adds Screen stays on, Steam Remote Play off, Keep games on this PC and the Virtual test controller.
* Save sync logs its results live, and Steam Input problems are detected and logged.

## Version 0.1.0

October 29, 2026, commit `cde0136`.

* The suite installs Steam, Decky Loader, EmuDeck and Developer Mode.
* Adds the game streaming cache with a size limit, games to keep and a cache size display.
* Adds Motion controls, the phone bottom screen and patched Azahar.
* Every emulator game gets a Nintendo pad layout, so both pad types land on the same buttons.
* The suite asks before changing programs installed before it.
* Adds Sync all saves, Fill in missing art, SteamGridDB key settings and Restart services.
* Flatpak Steam is replaced with native Steam, so controller layouts reach emulators.
