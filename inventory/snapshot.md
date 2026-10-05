# HTPC inventory snapshot

Generated 2026-10-05 by `scripts/inventory.sh`. Do not edit by hand.

## Hardware (summary)

```
Acer Aspire A515-44, AMD Ryzen 7 4700U with Radeon Graphics
Controllers connected: 
```

## OS

```
Bazzite 44.20260929 (2026-09-29T20:03:27Z)
Kernel: 7.2.7-ogc1.1.fc44.x86_64
Layered packages: none
```

## Kernel arguments (non default)

```
bluetooth.disable_ertm=1
pcie_pme=nomsi
pcie_port_pm=off
```

## Custom udev rules

```
99-controller-wakeup.rules
99-powercap.rules
```

## Displays (connected outputs, current mode; varies by setup)

```
eDP-1: 1920x1080@59.98
HDMI-A-1: 1920x1080@143.99
```

## Audio outputs (* = default)

```
* Renoir/Cezanne HDMI/DP Audio Controller Digital Stereo (HDMI) [Acer XF270H B]
  Ryzen HD Audio Controller Analog Stereo
```

## Steam non Steam shortcuts

```
EmulationStationDE: /run/media/redacted/Ballin/Emulation/tools/launchers/es-de/es-de.sh
Switchfin: flatpak fun.dragonfly.switchfin
youtube-tv-kiosk.sh: ~/.local/bin/youtube-tv-kiosk.sh
Minecraft Bedrock Launcher: flatpak io.mrarm.mcpelauncher
Kodi: flatpak tv.kodi.Kodi
DeckTube.AppImage: ~/Applications/DeckTube.AppImage
```

## Flatpak apps

```
app.xemu.xemu	0.8.136
com.brave.Browser	1.96.61
com.github.Matoking.protontricks	1.14.1
com.github.tchx84.Flatseal	2.4.1
com.supermodel3.Supermodel	0.3a-20260528-git-77d28ee
com.vysp3r.ProtonPlus	0.6.8
dev.deedles.Trayscale	v0.19.0
fun.dragonfly.switchfin	0.9.4
io.github.antimicrox.antimicrox	3.6.1
io.github.DenysMb.Kontainer	1.6.2
io.github.flattool.Warehouse	2.2.0
io.github.moonlight_mod.moonlight-installer	0.2.6
io.github.shiiion.primehack	1.0.9
io.missioncenter.MissionCenter	1.2.0
io.mrarm.mcpelauncher	v1.8.4
it.mijorus.gearlever	4.6.2
net.kuribo64.melonDS	1.1
org.DolphinEmu.dolphin-emu	2609
org.equicord.equibop	3.3.1
org.fkoehler.KTailctl	0.22.3
org.gnome.Firmware	49.0
org.kde.gwenview	26.04.3
org.kde.haruna	1.8.1
org.kde.kcalc	26.08.1
org.kde.okular	26.04.3
org.libretro.RetroArch	1.22.2
org.mozilla.firefox	157.0
org.ppsspp.PPSSPP	1.20.4
org.prismlauncher.PrismLauncher	11.1.1
org.scummvm.ScummVM	2026.3.0
org.signal.Signal	8.29.0
tv.kodi.Kodi	21.3-Omega
```

## Homebrew formulae (top level)

```
gh node tailscale 
```

## Decky Loader plugins

```
EmuDecky 1.0.10
```

## Custom systemd units

```
User:
  l3r3-quit.service
System (/etc/systemd/system):
  usb-wake.service
  plugin_loader.service
  ballin-symlink.service
  ballin-symlink.path
Enabled remote access services:
  sshd.service: enabled
  tailscaled.service: enabled
  krdpserver (user): enabled
```

## Scripts in ~/.local/bin

```
claude -> ~/.local/share/claude/versions/2.1.289
jellyfin-mpv-shim
kdeconnectd
l3r3-quit.py
wsdump
youtube-tv-kiosk.sh -> ~/Documents/git/personal/active/youtube-tv-kiosk/linux/youtube-tv-kiosk.sh
yt-dlp
```
