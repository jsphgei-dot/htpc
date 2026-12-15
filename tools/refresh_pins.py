#!/usr/bin/env python3
# Moves the root helper's pins to the newest Decky Loader release, using the SHA-256 GitHub recorded for each file, and
# linux/suite/azahar-release to the newest patched Azahar release (alphas and release candidates too, since the helper
# checks Azahar by its signature). Run it when you want a newer first install of either, then review and commit the change
import json
import re
import subprocess
from pathlib import Path

HELPER = Path(__file__).resolve().parents[1] / "linux/suite/htpc-suite-helper"
AZAHAR_RELEASE = HELPER.with_name("azahar-release")


def api(path):
    return json.loads(subprocess.run(["gh", "api", path], check=True, capture_output=True, text=True).stdout)


def digest(release, name):
    found = next(a["digest"] for a in release["assets"] if a["name"] == name)
    if not found.startswith("sha256:"):
        raise SystemExit(f"{name} has no SHA-256 on GitHub")
    return found.removeprefix("sha256:")


def main():
    decky = next(r for r in api("repos/SteamDeckHomebrew/decky-loader/releases") if not r["prerelease"] and not r["draft"])
    azahar = next(r for r in api("repos/jsphgei-dot/azahar-htpc/releases") if not r["draft"])
    if not any(a["name"] == "azahar-htpc.flatpak.sig" for a in azahar["assets"]):
        raise SystemExit(f"Azahar {azahar['tag_name']} has no signature, so the helper wouldn't install it")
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
    AZAHAR_RELEASE.write_text(azahar["tag_name"] + "\n", encoding="utf-8")
    print(f"Decky Loader {pins['DECKY_TAG']}, Azahar {azahar['tag_name']}")


if __name__ == "__main__":
    main()
