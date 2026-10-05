# HTPC

The software stack that turns a portable Bazzite laptop into a couch machine you run entirely from a controller: power it on (or wake it with the wired controller's Home button), land in Steam Big Picture, and launch YouTube, Jellyfin, Kodi or emulators without touching a keyboard or mouse.

**Hardware, briefly:** an Acer Aspire A515-44 laptop (Ryzen 7 4700U, Radeon Vega graphics with no AV1 hardware decode) connected over HDMI. It moves between setups, so the display varies. See [Displays](docs/boot-to-couch.md#displays).

## The stack

```
 Controller (Xbox / 8BitDo)  ·  phone via KDE Connect
            │
 ┌──────────▼───────────────────────────────────────────────┐
 │ Steam Big Picture  (autostarts at login)                 │
 │   Steam Input  ·  Decky Loader (EmuDecky)                │
 │   Shortcuts: YouTube TV kiosk · DeckTube · Switchfin ·   │
 │              Kodi · EmulationStation DE · Minecraft      │
 ├──────────────────────────────────────────────────────────┤
 │ Helpers: AntiMicroX (kiosk input) · l3r3-quit ·          │
 │          usb-wake · ballin-symlink                       │
 ├──────────────────────────────────────────────────────────┤
 │ KDE Plasma 6 on Wayland  (autologin)                     │
 ├──────────────────────────────────────────────────────────┤
 │ Bazzite (Fedora Atomic image, no layered packages)       │
 └──────────────────────────────────────────────────────────┘
   Remote management: Tailscale · SSH · KDE remote desktop
```

## Docs

| Doc | Covers |
|---|---|
| [Boot to couch](docs/boot-to-couch.md) | OS, autologin, Big Picture on startup, wake from suspend, displays, audio, updates |
| [Apps](docs/apps.md) | Everything launchable from Big Picture, and how each is wired in |
| [Input](docs/input.md) | Controllers, Steam Input vs AntiMicroX, the L3 + R3 quit helper, phone as remote |
| [Remote access](docs/remote-access.md) | Managing the machine without sitting at it |
| [Known issues and lessons](docs/known-issues.md) | Gotchas found the hard way, and open problems |

## Repo layout

* `configs/`: copies of every hand made config on the machine, with where each one is installed.
* `scripts/inventory.sh`: regenerates [`inventory/snapshot.md`](inventory/snapshot.md) from the live system (names and versions only, nothing identifying). Run it after changing the setup and commit the result, so the docs can be checked against reality.
* The YouTube TV kiosk has its own repo, [`youtube-tv-kiosk`](https://github.com/jsphgei-dot/youtube-tv-kiosk).
