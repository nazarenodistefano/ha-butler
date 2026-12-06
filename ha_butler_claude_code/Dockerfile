ARG BUILD_FROM
FROM ${BUILD_FROM}

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        python3 python3-aiohttp ttyd curl ca-certificates git ripgrep \
    && rm -rf /var/lib/apt/lists/*

# The official, unmodified Claude Code (native installer from Anthropic).
RUN curl -fsSL https://claude.ai/install.sh | bash \
    && cp -L /root/.local/bin/claude /usr/local/bin/claude \
    && rm -rf /root/.local /root/.claude

COPY bridge.py run.sh motd.sh /opt/butler/
RUN chmod +x /opt/butler/run.sh /opt/butler/motd.sh

CMD ["/opt/butler/run.sh"]
