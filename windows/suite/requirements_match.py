# Prints 1 when this Python already has every pinned package from a requirements file for this platform, and none of the
# full PySide6 packages from installs before the pins. install.ps1 runs it to leave the running tray app alone when
# nothing would change, since Windows can't replace files a running program holds open
import importlib.metadata
import re
import sys


def name(text):
    return re.sub(r"[-_.]+", "-", text).lower()


def main(path):
    installed = {name(d.metadata["Name"]): d.version for d in importlib.metadata.distributions()}
    pins = re.findall(r"(?m)^([\w.-]+)==([\w.]+)([^\\\n]*)", open(path, encoding="utf-8").read())
    for package, version, marker in pins:
        # Only the platform marker form the requirements files use, so a pin for the other platform is skipped
        wanted = re.search(r"sys_platform\s*==\s*[\"'](\w+)[\"']", marker)
        if wanted and wanted.group(1) != sys.platform:
            continue
        if installed.get(name(package)) != version:
            return 0
    return int("pyside6" not in installed and "pyside6-addons" not in installed)


if __name__ == "__main__":
    print(main(sys.argv[1]))
