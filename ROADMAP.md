# HTPC Suite Roadmap

Updated 22 December 2026

These are current plans, not promises. Items may change, move or be dropped, and nothing here has a delivery date. For planned items, the technologies listed are the current design and may change.

**Now** is being worked on. **Next** comes after the current work. **Later** is planned or being considered, not scheduled. What the suite can do today is in [`FEATURESET.md`](FEATURESET.md).

## Platforms

| Feature | Horizon | Platform | Adds | Replaces or changes |
|---|---|---|---|---|
| **Void Linux support**<br>Install and run the suite on Void Linux. | Next | Linux | Package installs through `xbps`<br>runit services and timers for the parts that run in the background | systemd stops being the only service manager the suite supports |
| **Run on any Linux**<br>Runs on systems the suite doesn't know, like Linux From Scratch. | Next | Linux | A fallback when no known package manager or service manager is found<br>Finding emulators installed outside Flatpak<br>Parts that can't work on a system show as unavailable | systemd, Flatpak and KDE Plasma become optional instead of assumed |

## Game library

| Feature | Horizon | Platform | Adds | Replaces or changes |
|---|---|---|---|---|
| **Local game folders**<br>Games on the PC's own drives join the library. | Next | Linux, Windows | A list of local library folders in `rom-links.toml`<br>A folder picker in the suite window | Library links scan local folders with the same rules as the share<br>Local games link straight to disk, never through the streaming cache |
| **Set up a PC as the share**<br>Make one PC the shared game folder, from the suite window. | Next | Linux, Windows | Linux: a Samba share, `smbpasswd` login, firewall `samba` service and SELinux label<br>Windows: `New-SmbShare` and an account with read access<br>Shows the address and login other PCs need | Replaces setting up the network share by hand |
| **Shared game list**<br>Every PC follows one list of the games on the share. | Now, on Nightly | Linux, Windows | `HTPC Suite/games.json`, with a permanent ID, title and art for each game<br>Each Steam account's save index filled from the saves on the share<br>3DS `.cia` games started straight from the share<br>Next: the PC with the share updates the list itself, at startup, daily and when files change | A PC no longer has to guess which games it's missing |
| **Saves first on the share**<br>Save sync never waits behind a game copy. | Now | Linux, Windows | One priority order for everything that reads from the share: save sync, then the game just started, then games picked to keep<br>The newest job first within one priority | Copies no longer share the network equally, so a large game copy can't hold a save back for minutes |
| **Sync progress and reminders**<br>See save sync and game downloads as they happen, and which games aren't synced. | Now, on Nightly | Linux, Windows | A checkbox under save sync, off until you turn it on<br>Notifications with the progress of save sync and of each game download (size, amount downloaded, speed and time left)<br>Reminders after startup and daily about games whose saves aren't on the share, and a **Sync status** list<br>A message over a game whose newest save may be missing<br>Linux: a short wait before shutdown or sleep while a save copies<br>Next on Windows: notifications that update in place with buttons, and the wait before shutdown | Replaces the planned line in a corner of the screen with the system's own notifications |
| **One player per game per account**<br>Stop two PCs playing the same game on one Steam account at once. | Later (paused) | Linux, Windows | A lock file for each game on the share, renewed every minute while playing<br>A Steam toast when a game is in use elsewhere | Save sync checks the lock before each game |
| **Choose your game shortcuts**<br>Pick which games get Steam shortcuts. | Shipped 9 Nov | Linux, Windows | A manual scan that lists games to pick from<br>A switch for automatic game detection | Detection no longer has to add every game it finds |

## Saves and settings

| Feature | Horizon | Platform | Adds | Replaces or changes |
|---|---|---|---|---|
| **A suite that leaves your PC as it was**<br>Installing the suite never changes the rest of the PC for good. | Now, on Nightly | Linux, Windows | The suite's own copies of the emulators next to any you already have<br>Windows: portable builds under the suite's folder<br>Linux: the suite's own `htpc-suite` Flatpak installation and emulator settings profiles<br>A clean PC test that installs, uses and uninstalls the suite and finds nothing left over | Stops installing, updating and adding overrides to programs you already had<br>Uninstall puts back everything the suite changed outside its own folders |
| **Couch settings that leave your desktop alone**<br>Emulators launched from Steam use their own settings. | Now | Linux, Windows | A separate settings profile for each emulator, set with `XDG_CONFIG_HOME` inside its Flatpak sandbox (built on Linux for every emulator but Cemu, waiting for its live run)<br>Windows: each emulator's portable or user folder option | Phases out writing the suite's settings into your own emulator configs<br>Switching it off deletes the profile instead of restoring old values |
| **Consistent saves on every PC**<br>One game's save keeps one name everywhere. | Now | Linux, Windows | One save name on the share for each game, whatever folder layout a PC uses<br>The same save layout set on every PC | Save sync stops copying each emulator's save paths as they are |
| **Saves ready for the first game**<br>On a newly set up PC, a game's saves are there the first time it starts. | Now, on Nightly | Linux, Windows | The first sync starts as soon as save sync turns on<br>A game that's starting gets its own saves before the full sync goes on | No more need for **Sync all saves** before the first game |
| **Tailscale at startup**<br>A shared folder reached through Tailscale is there after a restart. | Now, on Nightly | Linux | An optional checkbox under System, off until you turn it on | No more missing games until Tailscale is started by hand |

## Controls and screens

| Feature | Horizon | Platform | Adds | Replaces or changes |
|---|---|---|---|---|
| **Console bezels**<br>Console art instead of black bars in NES, SNES and N64 games, with a region choice and an off switch. | Now | Linux, Windows | Windows: EmuDeck's bezels fetched from a fixed commit and checked, with a RetroArch override for each core<br>An 8:7 picture for the American SNES art<br>American or Japanese art and a Show console bezels checkbox<br>Tested on Linux, untested on Windows | The Super Famicom art on SNES games is replaced. Black bars stay in emulators with no overlay support |
| **Phone as a motion controller**<br>Use your phone's gyro for motion controls in 3DS and Wii U games. | Now | Linux | The phone's gyro sent by Moonlight HTPC while it shows the bottom screen, no separate app<br>A Controller or Phone choice for motion controls | Azahar, Cemu and Dolphin can point at the phone instead of the local `evdevhook2` |
| **Smoother phone bottom screen**<br>The DS and 3DS bottom screen on your phone through game streaming. | Now | Linux | The suite's own patched Sunshine on the PC and Moonlight on the phone, touch included<br>USB play through the phone's USB tethering<br>Both screens in portrait for touch games, by default or per game, with the suite's own Moonlight HTPC<br>Pairing by scanning a QR code shown over the game | Retires VNC in the next Stable: `x11vnc` in its distrobox, the tap relay, the `adb` forward and the VNC password |
| **Phone screen on Windows**<br>The DS and 3DS bottom screen, both screens and phone motion on Windows PCs too. | Now | Windows | The suite's own Sunshine built for Windows<br>A screen for the bottom screen, on the laptop panel or a virtual display<br>The phone's motion in Azahar and Cemu | Linux only phone screen |
| **Phone screen on iPhone and iPad**<br>The bottom screen and both screens on an iPhone or iPad, with touch, tilt, camera and microphone. Waits until an iPhone is on hand to test with. | Later | Linux, Windows | A side by side layout of both screens for phones without Moonlight HTPC, which only stream in landscape<br>A web client the QR code opens in Safari, held upright, through a bridge on the PC that turns the stream into WebRTC<br>The PC's WiFi network in the QR code for the iPhone camera to join | Android only Moonlight HTPC for the full phone screen |
| **Phone hotspot from the PC**<br>The phone screen keeps working with weak or no WiFi, and the video no longer stalls while touching. | Next | Linux, Windows | The PC runs its own WiFi network for the phone, beside its normal connection<br>The pairing QR code joins the phone to it, with no password to type | The phone and PC both relying on the router |
| **Touch only games on the phone by default**<br>Touch only DS and 3DS games start with both screens on the phone. | Now | Linux | A list of touch games on the game share, shared by every PC and Steam account (done, on Nightly)<br>A way to edit the list in the suite, and an offer to add a game when you change its choice by hand | Both screens set game by game by hand |
| **Controller slots**<br>Choose which controller is which player. An early idea, not designed yet. | Later | Linux, Windows | A picture of the connected controllers to drag onto player slots, or pick with the pad<br>Player numbers that stay put when a pad disconnects and reconnects<br>A slot menu choosing each player's controller and motion controller, one device or two (such as an Xbox pad with a phone for motion)<br>Several phones as motion controllers for Wii and Wii U players | Player order set by connection order today, and motion by the first motion device connected |
| **Controller friendly suite screen**<br>The whole suite window, made for a controller, from one Steam shortcut. | Now, on Nightly | Linux, Windows | **HTPC Settings**, a Big Picture style settings window opened from Steam, with every part and setting, updates, save conflicts and the game cache<br>Text sized for the TV, high contrast, reduced motion, sound effects and animated focus<br>Steam's on screen keyboard for text boxes | Replaces the Update HTPC Suite shortcut. Replaces Panel in Steam (the Decky plugin), which is removed. Brings the couch actions to Windows |

## Couch system

| Feature | Horizon | Platform | Adds | Replaces or changes |
|---|---|---|---|---|
| **Reliable sleep**<br>The lid always sleeps and wakes cleanly with the share in use. | Now | Linux | Tests for the NetworkManager script that unmounts the share before sleep<br>Handling for the streaming cache's FUSE mount at sleep | Checks the current fix on Bazzite as well as Fedora |
| **Online play**<br>Play 3DS, GameCube, Wii and retro games online. | Later (exploring) | Linux, Windows | An Azahar room server on the share PC<br>Dolphin and RetroArch netplay<br>One player name and room address set in every emulator | Needs automatic updates and matching emulator versions on every PC first |
| **Screen stays on**<br>The TV doesn't dim during controller only use. | Shipped 4 Nov | Linux | KDE power settings that keep the display from dimming or turning off while plugged in | Nothing |
| **Remote Play off**<br>Games always run on this PC. | Shipped 3 Nov | Linux, Windows | Steam's streaming setting switched off for each Steam account | Nothing |

## Media apps

| Feature | Horizon | Platform | Adds | Replaces or changes |
|---|---|---|---|---|
| **More media server clients**<br>Controller friendly apps for Plex and other self hosted servers. | Later | Linux first | Choices to evaluate: Plex HTPC, Kodi and Emby Theater<br>Steam shortcuts and L3+R3 for the ones that work with a controller | Switchfin stays the Jellyfin client |

## The suite

| Feature | Horizon | Platform | Adds | Replaces or changes |
|---|---|---|---|---|
| **Install with winget**<br>`winget install` sets up HTPC Suite on Windows. | Now | Windows | HTPC Suite in winget's own package list, with each Stable release sent there automatically<br>The command in the Windows setup guide | Nothing, the setup program stays |
| **Stable and Nightly updates**<br>PCs get tested releases by default, or every change if they choose. | Now | Linux, Windows | An update channel setting<br>A `stable` branch on the newest release tag<br>A written release checklist | Updates stop following `main` by default |
| **One click setup**<br>One button installs the programs and turns on nearly every setting. | Next | Linux, Windows | One button at the top of the suite window that sets everything up in order<br>Parts that need Steam wait until it's installed and signed in | No more need to go through the whole suite to set up a PC |
| **Faster container tests**<br>The Linux end to end test runs every distro at once. | Next | Linux | A container name per distro so Fedora, Fedora with SDDM and the others run side by side<br>A host cache for the dnf and apt packages the installer adds | Replaces running the distros one after another, about 9 minutes a round with the Python and pip cache already in place |
| **Add your own apps and emulators**<br>An **Add an add-on** button sets up apps and emulators the suite does not include, and keeps them up to date. | Later | Linux, Windows | One standard description of how the suite installs, updates, launches and removes a program<br>A form that builds a new add-on from a Flatpak id, a winget id or a GitHub release<br>Add-ons saved as a folder you can share | Replaces waiting for an app to be built into the suite |
| **Controller friendly error banners**<br>Banners close with any controller button. | Shipped 18 Nov | Linux, Windows | Controller input read through evdev on Linux and XInput on Windows<br>A Where things are view with the suite's folders and logs | Banners no longer need a mouse or a timeout to close |
| **One password prompt**<br>Setup asks for your password once. | Shipped 5 Nov | Linux | A root helper that handles every system step of a setup | Replaces a separate password prompt at every system step |
