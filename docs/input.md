# Input

Everything is meant to work from a controller. A phone covers the rare cases that need typing or a pointer.

## Controllers

* **PowerA Xbox Series X controller (wired):** the main couch controller, and **the only one that can wake the laptop**. Its Home button wakes it from suspend (see [Wake from suspend](boot-to-couch.md#wake-from-suspend)).
* **8BitDo Ultimate / Pro 2:** also used, wired or wireless. It can't wake the laptop, so wake with the PowerA controller or the power button first.

## Steam Input vs AntiMicroX

**Steam Input** handles controllers for Big Picture, Steam games and most shortcuts.

The exception is anything that needs **keyboard emulation**. Steam Input fakes keyboard presses through XTest, which KWin restricts on Wayland, so they silently do nothing. An app navigated with arrow keys, Enter and Escape needs **AntiMicroX** instead (Flatpak `io.github.antimicrox.antimicrox`). AntiMicroX creates a real virtual input device that Wayland treats as hardware. For those shortcuts:

1. Set Steam Input to **Forced Off** in the shortcut's controller settings, so the raw controller passes through.
2. Start AntiMicroX with a profile from the app's launch script, and stop it on exit.

## L3 + R3 closes the focused app

`l3r3-quit` closes whatever window is focused when you press both sticks in, the same as Alt+F4. It's the universal way out of an app with no controller exit, and the only way to dismiss an unexpected popup (a dialog, an updater, a crash window) that grabs focus and can't be driven with a controller. **It must stay always on and instant.** Never pause it or add a delay, even to suit another app.

* Script: [`linux/bin/l3r3-quit.py`](../linux/bin/l3r3-quit.py), installed at `~/.local/bin/l3r3-quit.py`
* User service: [`linux/systemd-user/l3r3-quit.service`](../linux/systemd-user/l3r3-quit.service), installed at `~/.config/systemd/user/`, enabled for the graphical session
* On Windows, the same job is done by `l3r3-quit.exe`. See [Windows](windows.md#l3--r3-quit-helper).
* It listens to every gamepad without grabbing it, so games still get all input, and it picks up newly connected controllers within 5 seconds.
* When the focused window is an app's second screen window, such as an emulator's bottom screen, it closes the app's bigger window on the other screen instead, since closing only the bottom screen window leaves melonDS and Cemu running. A dialog still closes on its own. On Linux this runs as a small KWin script, with KWin's Window Close shortcut as the fallback.
* It fires the moment both sticks are down, with no hold delay, by design.

## Phone as a remote

For the moments a controller can't cover (typing a search, a stray dialog, a mouse only app), the phone becomes a full remote. Two pieces work together:

* **KDE Connect** (built into Plasma, app on the phone): remote mouse and keyboard. It sends whatever the phone's keyboard types to the laptop.
* **HeliBoard** ([HeliBorg/HeliBoard](https://github.com/HeliBorg/HeliBoard)), an open source Android keyboard, used as the phone keyboard inside KDE Connect, with a **custom D-pad layout**. Phone keyboards normally have no Escape key, and Escape is "back" in most couch apps. The custom layout adds **Esc** and **Tab** keys next to HeliBoard's arrow keys, which completes remote control: arrows to move, Enter to select, Esc to go back, Tab to jump between fields.

The layout is in [`shared/heliboard/dpad.json`](../shared/heliboard/dpad.json). It's HeliBoard's stock D-pad layout with two keys added to the middle row: `esc` (key code `-10017`) and `tab` (`-10014`). To install it on the phone:

1. In HeliBoard's settings, open **Secondary layouts**, then **D-pad**.
2. Replace the layout with the contents of `dpad.json` and save.
3. Open the D-pad with HeliBoard's **D-pad key** (turn it on in settings if it isn't showing), or set a space bar swipe to toggle the D-pad.

If remote input from the phone stops working, check `journalctl --user -b | grep kdeconnect` for "RemoteDesktop portal not authenticated". See [Known issues](known-issues.md#kde-connect-remote-input-refused). On Windows, KDE Connect has its own Windows build, and HeliBoard works the same since it runs on the phone.

## Phone as the DS, 3DS and GamePad bottom screen

DS, 3DS and Wii U games need a second, touchable screen, and the phone becomes that screen through game streaming: the suite's own Sunshine on the PC and [Moonlight](https://moonlight-stream.org) on the phone. Turn on **Phone bottom screen** and **EmuDeck couch fixes** in the suite. The first time, it downloads the patched Sunshine AppImage from [`sunshine-htpc`](https://github.com/jsphgei-dot/sunshine-htpc), checks its signature and unpacks it into `~/.local/share/htpc-suite/sunshine`, with its settings and pairings beside it. A Flatpak Sunshine's pairings are brought over, so a phone already paired with it needs no new PIN. The **Use the phone** switch in the HTPC Suite panel in Big Picture turns the phone screen on or off for the next game, like `ds-bottom-screen on` and `off`.

**On Windows** the part downloads the fork's signed zip instead, into `%LOCALAPPDATA%\htpc-suite\sunshine`, and works on a PC with a second screen: the game's launcher puts the bottom screen there and streams that screen to the phone while the game runs (see `docs/windows.md`). Both screens on the phone and the phone's motion are Linux only for now.

**The phone's microphone and cameras (Linux).** Moonlight HTPC sends them when **Send the phone's microphone** and **Send the phone's cameras** are on in its settings (both are off at first). `ds-phone-screen` makes a microphone called Phone microphone for each game, and `htpc-phone-cameras.service` makes two cameras, Phone front camera (`/dev/video60`) and Phone back camera (`/dev/video61`), which stay until the PC restarts. `ds-bottom-screen` sets the microphone in Azahar and melonDS and the cameras in Azahar (front for the inner camera, back for the two outer ones), leaves one you chose alone, and puts the defaults back when the game closes. A phone's camera is on only while a game reads it. The cameras need the `v4l2loopback` driver: Bazzite loads it at boot, and Fedora doesn't have it, so there only the microphone works.

**The phone's WiFi network.** Through the home router, touching the phone made the video stall (the router queued the video behind the phone's touch upload), while a network straight from the PC stayed smooth. So with **Use a WiFi network for the phone** on (the default), a game that shows its bottom screen on the phone starts the PC's own WiFi network once the game is fully downloaded, and stops it when the game closes. On Linux `htpc-phone-hotspot.service` runs it on a second WiFi interface (`htpcap0`, there only while the network is up) with its own `wpa_supplicant` and `dnsmasq`. NetworkManager is told to leave that interface alone, since it would use it for the home WiFi, and it removes networks it finds on the system's `wpa_supplicant` (`BUG-114`). It is on the home WiFi's channel since most cards run a hotspot beside a connection on one channel only, with the firewall zone `htpc-phone` (DHCP, DNS and Sunshine's ports). Its log is `journalctl -u htpc-phone-hotspot`. The PC is `10.42.0.1` there. On Windows it is the Mobile hotspot (`192.168.137.1`), and the owner's own name, password and on or off state are put back afterwards. The name and password are made once per PC (`~/.config/htpc-suite/phone-screen/hotspot.json`) and ride in the pairing QR code, so Moonlight HTPC keeps them with the PC: selecting the PC joins the network for Moonlight alone when it is up, and goes over the home network when it isn't. Android asks once to allow it. Pair the phone again after turning the setting on.

**Nothing to set up in Sunshine.** The fork's defaults are the settings the bottom screen needs (KWin capture, no pointer, no sound, H.264), and the suite writes them into its settings too. Sunshine's page asks for a new sign in on first use, so the suite makes one itself (`web-login.json` beside the settings, readable only by you), which also lets it pair a phone for you.

**Get Moonlight HTPC on the phone.** Install `moonlight-htpc.apk` from the [`moonlight-htpc` releases](https://github.com/jsphgei-dot/moonlight-htpc/releases), the suite's own Moonlight for Android. It installs beside the official Moonlight (as `com.limelight.htpc`), and on start it offers newer releases; Android installs one only over an app signed with the same key. It streams in portrait when the PC says its screen is portrait, and otherwise follows how the phone is held when the stream starts. The official Moonlight still works for the bottom screen alone, but always streams in landscape.

**Set up the phone once.** Start a DS or 3DS game. A QR code shows over it at the top right of the TV for 3 minutes: scan it with the phone's camera. The code opens a small page on Moonlight HTPC's site, which hands the pairing to the app (the details stay on the phone: they ride after the `#`, which browsers never send), or, on a phone without the app, goes to its install page; install it and scan again. Moonlight HTPC opens, adds the PC by its home or Tailscale address, checks it's the PC that showed the code (by its certificate) and pairs with the PIN in the code. The code closes when the phone connects. Then choose **Desktop** in Moonlight. Paired phones skip the code and just choose **Desktop**. With the official Moonlight, add the PC by its address (the suite row shows it, since Avahi isn't running for Moonlight to find it), select it, then select **Pair a phone** on the Phone bottom screen row and enter the PIN Moonlight shows; if no game is open, the suite starts Sunshine for the moment it takes. Moonlight HTPC turns **Use touchscreen as a trackpad** off by default so a tap lands where you touch; in the official Moonlight, turn it off in its settings.

**Sunshine's page.** **Open Sunshine page** on the row opens the suite's Sunshine in the browser with its sign in copied (user `htpc`, the password pasted from the clipboard), for its settings and paired phones. With no game open it runs Sunshine for 30 minutes, and a game that starts takes it over. Close any other Sunshine, like the Flatpak one: it holds the same ports, so the suite's Sunshine can't start and the QR code says so.

**Video.** The suite's Sunshine encodes with VAAPI from the PC's own drivers. Its other encoder, Vulkan, showed only black on a phone, so Sunshine uses it only when VAAPI isn't there.

When an EmuDeck launcher starts melonDS, Azahar or Cemu:

1. [`ds-bottom-screen`](../linux/bin/ds-bottom-screen) `prep` gives the bottom screen a screen of its own at 1920,0. With the TV connected and the lid open, that's the laptop panel at 1024x768 beside the TV, or at full resolution when **Lower laptop screen to 1024x768** is cleared on the Phone bottom screen row in HTPC Suite. With no separate screen (no TV, lid closed, or no panel), it's a 1024x768 virtual screen from Plasma's `krfb-virtualmonitor`. Then it switches the emulator to a separate bottom screen window (melonDS window 1, Cemu's GamePad view, and for Azahar a bottom screen only second window while the TV keeps its layout, or the separate windows layout when the patched Azahar from [Apps](apps.md) is not installed). On the laptop panel the TV shows the top screen alone, since the bottom screen is right beside it. On a virtual screen nobody can see it, so the TV keeps the hybrid layout (melonDS and the patched Azahar) and the bottom screen stays on the TV as well as the phone.
2. `ds-phone-screen.service` runs [`ds-phone-screen`](../linux/bin/ds-phone-screen), which finds that window and makes it fullscreen on the bottom screen. It then starts Sunshine for that one screen (`capture = kwin`, which KWin allows a host program without asking), with no sound so the TV keeps it, and with no pointer drawn into the picture (`capture_cursor = disabled`, the patch the fork adds).
3. When the phone connects, Sunshine's touchscreen appears in KWin, and the script maps it to the bottom screen every few seconds, so a reconnect lands there too.
4. On exit, the script stops Sunshine, and `restore` puts the normal layouts back, removes the virtual screen, puts the laptop panel back at full resolution and turns it off again while the TV is still connected.

**Why the suite has its own Sunshine.** KWin 6.8 refuses its screen capture to every sandboxed program, so the Flatpak Sunshine can't capture one screen without a prompt. KWin's capture also always draws the pointer, which the fork's patch leaves out. The virtual screen still comes from `krfb-virtualmonitor`, whose own VNC server gets a random password on port 5904 that nobody uses.

**Without WiFi.** Moonlight streams over UDP, which an `adb` port forward can't carry, so a cable needs the phone's USB tethering, which gives the PC and phone a network of their own. Tailscale works too, and was the snappy case it was tested on.

**Where the windows go.** Switch on **Emulator window rules** too. It merges KWin rules from [`linux/kwin/htpc-window-rules.kwinrules`](../linux/kwin/htpc-window-rules.kwinrules) into `~/.config/kwinrulesrc` (other rules are kept, and switching it off takes out only these): melonDS fullscreen, the melonDS and Azahar bottom screens fullscreen at 1920,0 (the panel or the virtual screen), and for Cemu the game fullscreen on the TV and the GamePad view fullscreen there too. The GamePad view can't take focus, so L3 + R3 closes the game rather than just the GamePad window. Without these rules Cemu opened both of its windows on the laptop panel.

**Both screens on the phone.** For games played by touch (Miitopia, Kirby Mass Attack), **Show both screens on the phone** on the Phone bottom screen row shows both screens stacked in portrait, and **Choose screens for each game** sets single games to Both screens or Bottom screen over that default. Games on the touch list show both screens without being set: the list is `touch-games.txt` in the `HTPC Suite` folder on the game share, so every PC and Steam account reads the same one. The suite puts its own copy there when the share has none (the first time **Choose screens for each game** opens), and the launcher reads the installed copy when the share is out of reach (it waits 3 s at most). Edit the share's copy to add or take off a game, one title per line; a title matches a ROM file name ignoring its extension, (region), [tags], case and punctuation. A game's own choice wins over the list, and the list over the default. The Steam panel has **Show both screens** and **Both screens for this game** for the game that's running. A change applies the next time the game starts. The launcher passes its arguments to `prep`, whose last one that isn't a flag is the ROM, and its file name picks the game's choice in `~/.config/htpc-suite/phone-screen/games`, then the touch list (lines of `both NAME` or `bottom NAME`; `ds-bottom-screen game both|bottom|default NAME` sets one, and `ds-bottom-screen both on|off` the default). For both screens, `prep` always uses a 768x1024 virtual screen, even with the TV and the laptop panel free, so the panel stays off and the TV keeps the hybrid layout. melonDS's window 1 shows both screens in its natural layout, and the patched Azahar's second window uses its Original layout (top screen over the bottom one). `ds-phone-screen` sees the bottom screen is taller than wide and sets Sunshine's `screen_orientation = portrait` (a sunshine-htpc setting), which Sunshine sends to Moonlight HTPC, so the stream starts upright. Wii U games always show the GamePad screen alone.

`ds-bottom-screen off` (and `on`) is the master switch. While it's off, the games keep their normal single screen layout. `ds-bottom-screen status` shows which bottom screen the next game will use.
