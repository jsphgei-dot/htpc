#!/usr/bin/env python3
# Refuses a foreground Bash call whose timeout is over 30 seconds so long work runs in the background with a watcher
import json
import sys

call = json.load(sys.stdin).get("tool_input", {})
if not call.get("run_in_background") and (call.get("timeout") or 0) > 30000:
    print(
        "Commands that need more than 30 s run in the background (run_in_background: true) with a Monitor reporting every 30 s, "
        "or every 3 min with system stats for long jobs like builds. Rerun it that way.",
        file=sys.stderr,
    )
    sys.exit(2)
