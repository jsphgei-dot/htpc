# Prints 1 when this Python has every pinned package from a requirements file for this platform, with all of their
# files on disk, and no other PySide6 package. install.ps1 runs it on a new environment before it uses it, and on an
# existing one to decide whether it can be reused.
# Every PySide6 wheel writes into the same PySide6 folder, so uninstalling one (PySide6_Addons, PySide6_Pdf and the
# rest) also deletes files the pinned Essentials wheel needs, such as PySide6\__init__.py. The file check catches
# such a half removed install, which made QtCore fail with "DLL load failed" (BUG-26)
import importlib.metadata
import re
import sys


def name(text):
    return re.sub(r"[-_.]+", "-", text).lower()


def pinned(path):
    pins = {}
    with open(path, encoding="utf-8") as f:
        text = f.read()
    for package, version, marker in re.findall(r"(?m)^([\w.-]+)==([\w.]+)([^\\\n]*)", text):
        # Only the platform marker form the requirements files use, so a pin for the other platform is skipped
        wanted = re.search(r"sys_platform\s*==\s*[\"'](\w+)[\"']", marker)
        if wanted and wanted.group(1) != sys.platform:
            continue
        pins[name(package)] = version
    return pins


def extra_pyside(pins):
    found = {name(d.metadata["Name"]) for d in importlib.metadata.distributions()}
    return sorted(n for n in found if n.startswith("pyside6") and n not in pins)


def complete(dist):
    # Compiled .pyc files come and go on their own, so only the files the wheel shipped count
    return all(f.locate().exists() for f in dist.files or [] if f.suffix != ".pyc")


def main(path):
    pins = pinned(path)
    installed = {name(d.metadata["Name"]): d for d in importlib.metadata.distributions()}
    for package, version in pins.items():
        dist = installed.get(package)
        if dist is None or dist.version != version or not complete(dist):
            return 0
    return int(not extra_pyside(pins))


if __name__ == "__main__":
    print(main(sys.argv[1]))
