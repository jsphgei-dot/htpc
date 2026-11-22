# Holds the app's text to the Microsoft Writing Style Guide (https://learn.microsoft.com/style-guide/welcome/).
# Runs in the pre-commit hook and CI through the unit tests, so new wording can't drift
import ast
import re
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
REPO = HERE.parent.parent
SKIP = {"mfusepy.py"}

# Each rule is what the guide says not to write, and what to write instead
RULES = (
    (r"(?<![-\w/.+])click(s|ed|ing)?\b(?! ?\+)", "use select, or click only for a mouse action"),
    (r"(?<![-\w/.])quit(s|ting)?\b(?!-|\.\w)", "use close"),
    (r"(?<![.\w])(log|logs|logged|logging) (in|on)\b|(?<![-\w/.])login\b(?!-|\.\w)|\bautologin\b", "use sign in"),
    (r"\bsign-in\b|\bsign-out\b", "use sign in or sign out as a verb"),
    (r"\bswitch(es|ed|ing)? (on|off)\b", "use turn on or turn off"),
    (r"\bpower (on|off)\b", "use turn on or turn off"),
    (r"\b(pick|picks|picked|picking)\b", "use select or choose"),
    (r"\bplease\b", "avoid please"),
    (r"\bthis machine\b", "use this PC"),
    (r"\bcancell(ed|ing)\b", "use canceled or canceling"),
)
COMPILED = [(re.compile(p, re.IGNORECASE), why) for p, why in RULES]
# One word labels are checked too, but other one word strings are usually commands, keys and paths
LABELS = {"Quit", "Exit", "Login", "Autologin"}
# Names other things depend on: the installed Windows task, and a command to type
KEPT = ("L3R3 Quit", "gh auth login")
MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
DATE_HEADING = re.compile(rf"(In testing|({MONTHS}) \d{{1,2}}( to (({MONTHS}) )?\d{{1,2}})?, \d{{4}})")


def problems(text):
    if " " not in text.strip() and text.strip() not in LABELS:
        return []
    for name in KEPT:
        text = text.replace(name, "")
    return [why for pattern, why in COMPILED if pattern.search(text)]


def python_text(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docs.add(id(first.value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            yield node.lineno, node.value


def panel_text(path):
    # Comments are left out, and only quoted text and text between tags can reach the screen
    source = re.sub(r"//.*|/\*.*?\*/", "", path.read_text(encoding="utf-8"))
    for number, line in enumerate(source.splitlines(), 1):
        for groups in re.findall(r'"([^"]*)"|`([^`]*)`|>([^<>{}]+)<', line):
            yield number, next((g for g in groups if g), "")


def installer_text(path):
    # What an installer prints: its messages and its help text. Function names and paths stay out
    source = path.read_text(encoding="utf-8")
    for match in re.finditer(r"<<-?\s*['\"]?(\w+)['\"]?\n(.*?)\n\1\b", source, re.DOTALL):
        line = source.count("\n", 0, match.start(2)) + 1
        for offset, text in enumerate(match[2].splitlines()):
            yield line + offset, text
    for number, line in enumerate(source.splitlines(), 1):
        if re.match(r"\s*(.*\|\|\s*)?(say|warn|Say|Write-Warning|Write-Host|Write-Error)\b", line):
            for groups in re.findall(r"\"([^\"]*)\"|'([^']*)'", line):
                yield number, next((g for g in groups if g), "")


class Wording(unittest.TestCase):
    def test_the_app_follows_the_microsoft_style_guide(self):
        found = []
        for path in sorted(HERE.glob("*.py")):
            if path.name not in SKIP:
                found += [f"{path.name}:{n}: {why}: {t.strip()[:90]}" for n, t in python_text(path) for why in problems(t)]
        panel = REPO / "linux/decky/htpc-suite/src/index.tsx"
        found += [f"{panel.name}:{n}: {why}: {t.strip()[:90]}" for n, t in panel_text(panel) for why in problems(t)]
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_the_installers_follow_it_too(self):
        found = []
        for name in ("linux/install.sh", "windows/install.ps1"):
            found += [f"{name}:{n}: {why}: {t.strip()[:90]}" for n, t in installer_text(REPO / name) for why in problems(t)]
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_the_installer_check_reads_messages_and_help(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "install.sh"
            path.write_text('usage() {\n cat <<EOF\n  --on  switch on a part\nEOF\n}\nsay "Switching on parts"\npick_python() { :; }\n')
            text = [t for _, t in installer_text(path)]
        self.assertEqual([bool(problems(t)) for t in text], [True, True])

    def test_the_changelog_follows_it_too(self):
        lines = (HERE / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()
        found = [f"{n}: {why}: {l[:90]}" for n, l in enumerate(lines, 1) for why in problems(l)]
        found += [
            f"{n}: use a date like November 20, 2026: {l}"
            for n, l in enumerate(lines, 1)
            if l.startswith("## ") and not DATE_HEADING.fullmatch(l[3:])
        ]
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_the_rules_catch_what_they_should(self):
        for bad in (
            "Click the game",
            "Quit",
            "To close it, select Quit.",
            "Log in to Steam",
            "Turned it, switched on",
            "Please wait now",
            "Update cancelled now",
        ):
            self.assertTrue(problems(bad), bad)
        for fine in ("Right-click the tray icon", "Ctrl+click to open", "l3r3-quit.service", "Select a game", "Update canceled"):
            self.assertEqual(problems(fine), [], fine)


if __name__ == "__main__":
    unittest.main()
