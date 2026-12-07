# HA Butler Claude Code

Lets HA Butler use your **Claude subscription** (Pro, Max, Team) instead of an API key.

Anthropic allows other tools to use a Claude subscription only by running the official, unmodified Claude Code, signed in with your own account through Anthropic's login. This add-on does exactly that: it installs Claude Code from Anthropic and runs it when you chat with Butler.

## Setup

1. Start the add-on and open its web UI (the "Claude Code" panel).
2. In Home Assistant, Devices & services shows HA Butler as discovered: press Configure, open the "Sign in to Claude" link, approve and paste the code back. (The terminal in this add-on's panel also works: `claude auth login`.)
3. Home Assistant shows a new "HA Butler" device to configure: confirm it. If it does not, add the HA Butler integration and choose "Claude subscription"; the address and token are printed in this add-on's log.

## How it works

- Butler sends your message to this add-on, which runs `claude -p` with your session.
- Claude Code reaches Home Assistant only through HA Butler's own tool endpoint, with all of Claude Code's built-in tools (shell, files, web) turned off.
- Every change still waits for your **Approva** in the Butler panel.
- Usage counts against your Claude plan. Anthropic may change how plan usage applies to tools like this one.
