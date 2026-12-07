#!/usr/bin/env python3
"""Stands in for the claude CLI in tests: records its arguments, prints stream-json."""

import json
import os
import sys

args = sys.argv[1:]
with open(os.environ["FAKE_CLAUDE_LOG"], "a") as log:
    log.write(json.dumps(args) + "\n")

if args[:2] == ["auth", "status"]:
    logged_in = os.environ.get("FAKE_CLAUDE_LOGGED_IN") == "1" or os.path.exists(
        os.environ["FAKE_CLAUDE_LOG"] + ".loggedin"
    )
    print(json.dumps({"loggedIn": logged_in, "authMethod": "claude.ai" if logged_in else "none"}))
    sys.exit(0 if logged_in else 1)

if args[:2] == ["auth", "login"]:
    print("\x1b[1mBrowser didn't open? Use the url below to sign in:\x1b[0m\r")
    print("https://claude.ai/oauth/authorize?code=true&client_id=abc&state=xyz\r", flush=True)
    code = input("Paste code here if prompted > ")
    if code.strip() != "good-code":
        print("Invalid code", flush=True)
        sys.exit(1)
    open(os.environ["FAKE_CLAUDE_LOG"] + ".loggedin", "w").close()
    print("Login successful. Press Enter to continue", flush=True)
    input()
    sys.exit(0)

if os.environ.get("FAKE_CLAUDE_FAIL"):
    print("Invalid API key · Please run /login", file=sys.stderr)
    sys.exit(1)

print(json.dumps({"type": "system", "subtype": "init"}))
print(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "Ciao da Claude Code"}]}}))
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "Ciao da Claude Code"}))
