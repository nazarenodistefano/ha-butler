# HA Butler Claude Code

Lets HA Butler use your **Claude subscription** (Pro, Max, Team) instead of an API key.

Anthropic allows other tools to use a Claude subscription only by running the official, unmodified Claude Code, signed in with your own account through Anthropic's login. This add-on does exactly that: it installs Claude Code from Anthropic and runs it when you chat with Butler.

## Setup

1. Press **Start**. On its first start the add-on installs HA Butler and ha-mcp into Home Assistant and **restarts Home Assistant once** (turn off *Install HA Butler in Home Assistant* in the options if you manage them with HACS; a copy installed by HACS is never touched).
2. After the restart Home Assistant shows *"New device discovered: HA Butler"*. Press **Configure**, open the **Sign in to Claude** link, approve and paste the code back.
3. Open **Butler** in the sidebar.

Newer HA Butler releases are copied in when the add-on starts and load with the next restart of Home Assistant.

## How it works

- Butler sends your message to this add-on, which runs `claude -p` with your session.
- Claude Code reaches Home Assistant only through HA Butler's own tool endpoint, with all of Claude Code's built-in tools (shell, files, web) turned off.
- Every change still waits for your **Approva** in the Butler panel.
- Usage counts against your Claude plan. Anthropic may change how plan usage applies to tools like this one.
