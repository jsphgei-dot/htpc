# Remote access

For managing the machine from elsewhere, so the couch screen never needs a desktop session.

| Tool | Use | Notes |
|---|---|---|
| **Tailscale** | Private network to reach the machine from anywhere | Installed with Homebrew (`tailscaled.service`). KTailctl and Trayscale (Flatpaks) give a tray icon |
| **SSH** | Shell access | `sshd.service` enabled. Best reached over Tailscale rather than exposed to the LAN or internet |
| **KDE remote desktop** (krdp) | Full desktop over RDP | User service `app-org.kde.krdpserver.service`, enabled |
| **KDE Connect** | Phone as remote, notifications, file sharing | See [Input](input.md#phone-as-a-remote) |

All three management paths (Tailscale, SSH, RDP) give full control of the machine, so keep their accounts and keys tight.
