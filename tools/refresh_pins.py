#!/usr/bin/env python3
# Moves the root helper's pins to the newest Decky Loader release, using the SHA-256 GitHub recorded for each file, and
# shared/suite/release-pins to the newest signed patched Azahar and Sunshine releases (alphas and release candidates
# too, since both are checked by their signature). Run it when you want newer installs, then review and commit the change
import json
import re
import subprocess
from pathlib import Path

HELPER = Path(__file__).resolve().parents[1] / "linux/suite/htpc-suite-helper"
PINS = HELPER.parents[2] / "shared/suite/release-pins"
# Each patched program's repo and the files whose signatures have to be there
PATCHED = {
    "azahar": ("jsphgei-dot/azahar-htpc", ("azahar-htpc.flatpak.sig", "azahar-htpc-windows-x64.zip.sig")),
    "sunshine": ("jsphgei-dot/sunshine-htpc", ("sunshine-htpc.AppImage.sig",)),
}


def api(path):
    return json.loads(subprocess.run(["gh", "api", path], check=True, capture_output=True, text=True).stdout)


def digest(release, name):
    found = next(a["digest"] for a in release["assets"] if a["name"] == name)
    if not found.startswith("sha256:"):
        raise SystemExit(f"{name} has no SHA-256 on GitHub")
    return found.removeprefix("sha256:")


def main():
    decky = next(r for r in api("repos/SteamDeckHomebrew/decky-loader/releases") if not r["prerelease"] and not r["draft"])
    tags = {}
    for name, (repo, sigs) in PATCHED.items():
        release = next(r for r in api(f"repos/{repo}/releases") if not r["draft"])
        if not set(sigs) <= {a["name"] for a in release["assets"]}:
            raise SystemExit(f"{name} {release['tag_name']} has no signature, so the suite wouldn't install it")
        tags[name] = release["tag_name"]
    pins = {
        "DECKY_TAG": decky["tag_name"],
        "DECKY_SHA256_X86_64": digest(decky, "PluginLoader"),
        "DECKY_SHA256_ARM64": digest(decky, "PluginLoader-arm64"),
    }
    text = HELPER.read_text(encoding="utf-8")
    for key, value in pins.items():
        text, count = re.subn(rf"^{key}=.*$", f"{key}={value}", text, flags=re.M)
        if count != 1:
            raise SystemExit(f"{key} isn't in the helper")
    HELPER.write_text(text, encoding="utf-8")
    lines = PINS.read_text(encoding="utf-8").splitlines()
    for name, tag in tags.items():
        at = next(i for i, line in enumerate(lines) if line.split()[:1] == [name])
        lines[at] = f"{name} {tag}"
    PINS.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Decky Loader {pins['DECKY_TAG']}, " + ", ".join(f"{n} {t}" for n, t in tags.items()))


if __name__ == "__main__":
    main()
