#!/usr/bin/with-contenv bash
# with-contenv: s6-overlay only passes the container environment (SUPERVISOR_TOKEN)
# to scripts that ask for it.
# Start the bridge for HA Butler and a terminal (in the add-on's web UI)
# where you sign in to Claude Code with your own Claude account.
set -euo pipefail

export HOME=/data/home
export DISABLE_AUTOUPDATER=1
# Approvals can take a while: let tool calls wait up to 15 minutes.
export MCP_TOOL_TIMEOUT=900000
export MCP_TIMEOUT=30000
mkdir -p "$HOME" /data/workspace
grep -q motd.sh "$HOME/.bashrc" 2>/dev/null || echo "/opt/butler/motd.sh" >> "$HOME/.bashrc"

python3 /opt/butler/bridge.py &
cd /data/workspace
exec ttyd --port 7681 --writable bash --login
