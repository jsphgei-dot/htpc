# Changelog

What changed in HTPC Suite, newest first. The suite has no version numbers yet, so changes are listed by date.

## In testing

These are on the `feat/separable-suite` branch and reach `main` once its testing is finished.

### New

* The suite keeps its own copies of programs, so it leaves the ones already on the PC alone. Windows gets portable emulators, Switchfin, Brave and AntiMicroX. Linux gets its own Flatpak installation and emulator settings profile.
* The Windows kiosk keeps its data in the suite's folders.
* A changelog, opened with the **What's new** button in the suite window.
* The app's text follows the Microsoft Writing Style Guide. Some names change, including **Close HTPC Suite**, **L3 + R3 close** and **Automatic sign in**.

### Fixed

* Updates started from Steam finish properly, end their Steam session and restart the kiosk on its own copies.
* Cemu installs correctly from its zip release.
* A false controller banner no longer appears.
* Screens reset after games, and patched Azahar starts correctly.
* One stuck X11 connection no longer freezes the others in the relay.
* PCSX2 closes on Linux without a shutdown prompt.
* The suite finds the real Documents folder on Windows when it has been moved.
* PS2 memory cards that hold saves are kept out of automatic conversion.
* Share sleep options stay on fstab mounts, and save sync gathers RetroArch core saves.

## November 20, 2026

* Adds console bezels with a region choice and an off switch. These are untested on Windows.
* Windows runs on the suite's own pinned Python, and failed kiosk updates are no longer hidden.

## November 17 to 19, 2026

* Linux runs on the suite's own pinned Python, so an OS Python upgrade can't break the tray app.
* Banners close with the controller, show kiosk errors and appear over full screen windows on KDE Wayland.
* Adds **Where things are**, which lists the suite's folders and logs.
* Updates install a missing program that a part that's turned on needs.
* The Linux kiosk starts again after a fix to its client hints files.
* Tray part toggles are grouped into submenus.
* A lost ROM share no longer hangs a game launch, and saves sync when it returns.
* The Azahar bottom screen stays on the phone.

## November 8 to 16, 2026

* The laptop no longer hangs at sleep with the shared ROM folder mounted.
* Linux games start in seconds by syncing only that emulator's saves first.
* The Steam session ends as soon as a Linux game closes.
* Adds a manual game scan, a switch for automatic game detection, and a choice of which games get Steam shortcuts.
* Adds tentative GNOME GDM support to automatic sign in.
* L3 + R3 closes DS and 3DS games reliably, and the laptop panel turns off after a game.
* Linux Steam shortcuts have their own ids, so another PC's shortcuts can't take them over.

## November 3 to 5, 2026

* Updates can be installed from Steam with a controller, with update notices over Big Picture on Windows.
* Programs an update changes restart while open, through Steam when Steam started them.
* The password is asked for once per setup instead of at every system step.
* The shared ROM folder reconnects by itself, and says so when a game's file is missing.
* Adds Screen stays on, Steam Remote Play off, Keep games on this PC and the Virtual test controller.
* Save sync logs its results live, and Steam Input problems are detected and logged.

## October 26 to 29, 2026

* The suite installs Steam, Decky Loader, EmuDeck and Developer Mode.
* Adds the game streaming cache with a size limit, games to keep and a cache size display.
* Adds Motion controls, the phone bottom screen and patched Azahar.
* Every emulator game gets a Nintendo pad layout, so both pad types land on the same buttons.
* The suite asks before changing programs installed before it.
* Adds Sync all saves, Fill in missing art, SteamGridDB key settings and Restart services.
* Flatpak Steam is replaced with native Steam, so controller layouts reach emulators.
