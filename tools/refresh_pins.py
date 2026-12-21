#!/usr/bin/env python3
# Moves shared/suite/release-pins to the newest signed patched Azahar, melonDS and Sunshine releases (alphas and release
# candidates too, since each is checked by its signature). Run it when you want newer installs, then review and
# commit the change
import json
import subprocess
from pathlib import Path

PINS = Path(__file__).resolve().parents[1] / "shared/suite/release-pins"
# Each patched program's repo and the files whose signatures have to be there
PATCHED = {
    "azahar": ("jsphgei-dot/azahar-htpc", ("azahar-htpc.flatpak.sig", "azahar-htpc-windows-x64.zip.sig")),
    "cemu": ("jsphgei-dot/cemu-htpc", ("cemu-htpc-windows-x64.zip.sig",)),
    "melonds": ("jsphgei-dot/melonds-htpc", ("melonds-htpc-windows-x64.zip.sig",)),
    "sunshine": ("jsphgei-dot/sunshine-htpc", ("sunshine-htpc.AppImage.sig",)),
}


def api(path):
    return json.loads(subprocess.run(["gh", "api", path], check=True, capture_output=True, text=True).stdout)


def main():
    tags = {}
    for name, (repo, sigs) in PATCHED.items():
        release = next(r for r in api(f"repos/{repo}/releases") if not r["draft"])
        if not set(sigs) <= {a["name"] for a in release["assets"]}:
            raise SystemExit(f"{name} {release['tag_name']} has no signature, so the suite wouldn't install it")
        tags[name] = release["tag_name"]
    lines = PINS.read_text(encoding="utf-8").splitlines()
    for name, tag in tags.items():
        at = next(i for i, line in enumerate(lines) if line.split()[:1] == [name])
        lines[at] = f"{name} {tag}"
    PINS.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(", ".join(f"{n} {t}" for n, t in tags.items()))


if __name__ == "__main__":
    main()
