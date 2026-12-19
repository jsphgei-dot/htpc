# Optional extras kept apart from the suite. Each is a folder in add-ons beside the installed suite with an add_on.py
# that sets ADD_ON, and a stage.sh or stage.ps1 the installer runs to bring in its files
import importlib.util
import sys
from pathlib import Path

FOLDER = Path(__file__).resolve().parent / "add-ons"
ADD_ONS = []


class AddOn:
    key = ""
    name = ""
    # The parts it adds, by key
    parts = ()
    # A log of its errors, one JSON object a line, which the tray shows as banners with these steps
    error_log = None
    error_title = ""
    error_steps = ()

    # Adds its parts with core.add_part
    def register(self, core):
        raise NotImplementedError

    # What is newer than the installed files, or nothing
    def behind(self):
        return ""

    # The git checkout an update pulls, if it came from one
    def repo(self):
        return ""

    # Runs before a suite update refreshes the placed files. True when the parts moved, so what names them is redone
    def before_refresh(self):
        return False

    # Values its Steam shortcuts can use in steam-games.toml
    def template_values(self):
        return {}

    # Rows for the folders and logs window, as group, name and path
    def paths(self):
        return []

    # Adds its health checks to smoke.py with check, and need to fail one
    def probes(self, check, need):
        pass


# One that breaks is left out and reported, so it never stops the suite
def load(core):
    ADD_ONS.clear()
    for script in sorted(FOLDER.glob("*/add_on.py")):
        try:
            spec = importlib.util.spec_from_file_location(f"add_on_{script.parent.name}", script)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            module.ADD_ON.register(core)
            ADD_ONS.append(module.ADD_ON)
        except Exception as e:
            print(f"Couldn't load the add-on {script.parent.name}: {e}", file=sys.stderr)
