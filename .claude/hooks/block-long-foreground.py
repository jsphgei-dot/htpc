#!/usr/bin/env python3
# Refuses a foreground Bash call that may run over 30 seconds, by its own timeout or a shell timeout or sleep in it,
# so long work runs in the background with a watcher
import json
import re
import sys

call = json.load(sys.stdin).get("tool_input", {})
command = call.get("command") or ""
# A shell timeout or sleep of N seconds (or N m, N h), as in "timeout 110 cmd", "timeout -k 5 90s cmd" or "sleep 45"
waits = re.findall(r"\b(?:timeout(?:\s+-{1,2}\S+(?:\s+\d+[smh]?)?)*|sleep)\s+(\d+(?:\.\d+)?)([smh]?)\b", command)
longest = max((float(n) * {"": 1, "s": 1, "m": 60, "h": 3600}[unit] for n, unit in waits), default=0)
if not call.get("run_in_background") and ((call.get("timeout") or 0) > 30000 or longest > 30):
    print(
        "Commands that may need more than 30 s, by the tool's timeout or a shell timeout or sleep in them, run in the "
        "background (run_in_background: true) with a Monitor reporting every 30 s, or every 3 min with system stats for "
        "long jobs like builds. Rerun it that way.",
        file=sys.stderr,
    )
    sys.exit(2)
