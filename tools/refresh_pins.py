#!/usr/bin/env python3
# Moves the root helper's pins to the newest Decky Loader and patched Azahar releases, using the SHA-256 GitHub recorded
# for each file. Run it when you want a newer first install of either, then review and commit the change
import json
import re
import subprocess
from pathlib import Path

HELPER = Path(__file__).resolve().parents[1] / "linux/suite/htpc-suite-helper"


def api(path):
    return json.loads(subprocess.run(["gh", "api", path], check=True, capture_output=True, text=True).stdout)


def digest(release, name):
    found = next(a["digest"] for a in release["assets"] if a["name"] == name)
    if not found.startswith("sha256:"):
        raise SystemExit(f"{name} has no SHA-256 on GitHub")
    return found.removeprefix("sha256:")


def main():
    decky = next(r for r in api("repos/SteamDeckHomebrew/decky-loader/releases") if not r["prerelease"] and not r["draft"])
    azahar = api("repos/jsphgei-dot/azahar-htpc/releases/latest")
    pins = {
        "DECKY_TAG": decky["tag_name"],
        "DECKY_SHA256_X86_64": digest(decky, "PluginLoader"),
        "DECKY_SHA256_ARM64": digest(decky, "PluginLoader-arm64"),
        "AZAHAR_TAG": azahar["tag_name"],
        "AZAHAR_SHA256": digest(azahar, "azahar-htpc.flatpak"),
    }
    text = HELPER.read_text(encoding="utf-8")
    for key, value in pins.items():
        text, count = re.subn(rf"^{key}=.*$", f"{key}={value}", text, flags=re.M)
        if count != 1:
            raise SystemExit(f"{key} isn't in the helper")
    HELPER.write_text(text, encoding="utf-8")
    print(f"Decky Loader {pins['DECKY_TAG']}, Azahar {pins['AZAHAR_TAG']}")


if __name__ == "__main__":
    main()
