#!/usr/bin/env python3
"""Stands in for the claude CLI in tests: records its arguments, prints stream-json."""

import json
import os
import sys

args = sys.argv[1:]
with open(os.environ["FAKE_CLAUDE_LOG"], "a") as log:
    log.write(json.dumps(args) + "\n")

if args[:2] == ["auth", "status"]:
    logged_in = os.environ.get("FAKE_CLAUDE_LOGGED_IN") == "1"
    print(json.dumps({"loggedIn": logged_in, "authMethod": "claude.ai" if logged_in else "none"}))
    sys.exit(0 if logged_in else 1)

if os.environ.get("FAKE_CLAUDE_FAIL"):
    print("Invalid API key · Please run /login", file=sys.stderr)
    sys.exit(1)

print(json.dumps({"type": "system", "subtype": "init"}))
print(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "Ciao da Claude Code"}]}}))
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "Ciao da Claude Code"}))
