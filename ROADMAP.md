# HTPC Suite Roadmap

Updated 22 November 2026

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
| **Game details in Big Picture**<br>Fill the Game Info page for emulator games. | Later | Linux | The MetaDeck plugin through Decky Loader, with data from IGDB | Nothing. The Game Info page is blank today |
| **One player per game per account**<br>Stop two PCs playing the same game on one Steam account at once. | Later (paused) | Linux, Windows | A lock file for each game on the share, renewed every minute while playing<br>A Steam toast when a game is in use elsewhere | Save sync checks the lock before each game |
| **Choose your game shortcuts**<br>Pick which games get Steam shortcuts. | Shipped 9 Nov | Linux, Windows | A manual scan that lists games to pick from<br>A switch for automatic game detection | Detection no longer has to add every game it finds |

## Saves and settings

| Feature | Horizon | Platform | Adds | Replaces or changes |
|---|---|---|---|---|
| **A suite that leaves your PC as it was**<br>Installing the suite never changes the rest of the PC for good. | Next | Linux, Windows | The suite's own copies of the emulators, Brave and AntiMicroX, next to any you already have<br>Windows: portable builds under the suite's folder<br>Linux: the suite's own `htpc-suite` Flatpak installation (built, waiting for its live run)<br>A clean PC test that installs, uses and uninstalls the suite and finds nothing left over | Stops installing, updating and adding overrides to programs you already had<br>Uninstall puts back everything the suite changed outside its own folders |
| **Couch settings that leave your desktop alone**<br>Emulators launched from Steam use their own settings. | Now | Linux, Windows | A separate settings profile for each emulator, set with `XDG_CONFIG_HOME` inside its Flatpak sandbox (built on Linux for every emulator but Cemu, waiting for its live run)<br>Windows: each emulator's portable or user folder option | Phases out writing the suite's settings into your own emulator configs<br>Switching it off deletes the profile instead of restoring old values |
| **Consistent saves on every PC**<br>One game's save keeps one name everywhere. | Now | Linux, Windows | One save name on the share for each game, whatever folder layout a PC uses<br>The same save layout set on every PC | Save sync stops copying each emulator's save paths as they are |

## Controls and screens

| Feature | Horizon | Platform | Adds | Replaces or changes |
|---|---|---|---|---|
| **Console bezels**<br>Console art instead of black bars in NES, SNES and N64 games, with a region choice and an off switch. | Now | Linux, Windows | Windows: EmuDeck's bezels fetched from a fixed commit and checked, with a RetroArch override for each core<br>An 8:7 picture for the American SNES art<br>American or Japanese art and a Show console bezels checkbox<br>Tested on Linux, untested on Windows | The Super Famicom art on SNES games is replaced. Black bars stay in emulators with no overlay support |
| **Phone as a motion controller**<br>Use your phone's gyro for motion controls. | Later | Linux | A DSU (cemuhook) server app on the phone, over WiFi<br>A Controller or Phone choice for motion controls | Azahar, Cemu and Dolphin can point at the phone instead of the local `evdevhook2` |
| **Smoother phone bottom screen**<br>The DS and 3DS bottom screen on your phone through game streaming. | Later | Linux | Sunshine on the PC and Moonlight on the phone<br>USB play kept through an `adb` forward | Phases out VNC: `x11vnc` in its distrobox, the tap relay, the virtual screen's VNC server and the VNC password |
| **Controller friendly suite screen**<br>Use the suite from the couch through one Steam shortcut. | Next | Windows, then Linux | Status for the share, saves and errors<br>Updates, save sync and conflicts, games to keep, missing art and service restarts<br>Full controller navigation with safe confirm steps | Brings Panel in Steam's couch actions to Windows. Installing parts, Reset and sign in details stay in the desktop window |

## Couch system

| Feature | Horizon | Platform | Adds | Replaces or changes |
|---|---|---|---|---|
| **Reliable sleep**<br>The lid always sleeps and wakes cleanly with the share in use. | Now | Linux | Tests for the NetworkManager script that unmounts the share before sleep<br>Handling for the streaming cache's FUSE mount at sleep | Checks the current fix on Bazzite as well as Fedora |
| **Online play**<br>Play 3DS, GameCube, Wii and retro games online. | Later (exploring) | Linux, Windows | An Azahar room server on the share PC<br>Dolphin and RetroArch netplay<br>One player name and room address set in every emulator | Needs automatic updates and matching emulator versions on every PC first. Plan in [`docs/netplay.md`](docs/netplay.md) |
| **Screen stays on**<br>The TV doesn't dim during controller only use. | Shipped 4 Nov | Linux | KDE power settings that keep the display from dimming or turning off while plugged in | Nothing |
| **Remote Play off**<br>Games always run on this PC. | Shipped 3 Nov | Linux, Windows | Steam's streaming setting switched off for each Steam account | Nothing |

## Media apps

| Feature | Horizon | Platform | Adds | Replaces or changes |
|---|---|---|---|---|
| **Video kiosk add-on**<br>A couch video app that sits beside Jellyfin. | Later | Linux, Windows | An optional add-on from its own repo, installed by the suite, with a neutral name and no bundled ad blocker<br>Launched from a Steam shortcut and closed with L3+R3 | Leaves the first public release of the suite |
| **More media server clients**<br>Controller friendly apps for Plex and other self hosted servers. | Later | Linux first | Choices to evaluate: Plex HTPC, Kodi, Emby Theater and Jellyfin Desktop<br>Steam shortcuts and L3+R3 for the ones that work with a controller | Switchfin stays the Jellyfin client unless another one proves better |

## The suite

| Feature | Horizon | Platform | Adds | Replaces or changes |
|---|---|---|---|---|
| **Stable and Nightly updates**<br>PCs get tested releases by default, or every change if they choose. | Now | Linux, Windows | An update channel setting<br>A `stable` branch on the newest release tag<br>A written release checklist | Updates stop following `main` by default |
| **Faster container tests**<br>The Linux end to end test runs every distro at once. | Next | Linux | A container name per distro so Fedora, Fedora with SDDM and Linux Mint run side by side<br>A host cache for the dnf and apt packages the installer adds | Replaces running the distros one after another, about 9 minutes a round with the Python and pip cache already in place |
| **Controller friendly error banners**<br>Banners close with any controller button. | Shipped 18 Nov | Linux, Windows | Controller input read through evdev on Linux and XInput on Windows<br>A Where things are view with the suite's folders and logs | Banners no longer need a mouse or a timeout to close |
| **One password prompt**<br>Setup asks for your password once. | Shipped 5 Nov | Linux | A root helper that handles every system step of a setup | Replaces a separate password prompt at every system step |
