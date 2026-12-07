ARG BUILD_FROM=ghcr.io/home-assistant/amd64-base-debian:bookworm
FROM ${BUILD_FROM}
ARG BUILD_ARCH=amd64
ARG TTYD_VERSION=1.7.7

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        python3 python3-aiohttp curl ca-certificates git ripgrep \
    && rm -rf /var/lib/apt/lists/*

# ttyd (web terminal for the add-on panel) is not packaged in Debian bookworm:
# use the static binary from the project's releases.
RUN case "${BUILD_ARCH}" in \
        amd64) arch=x86_64 ;; \
        aarch64) arch=aarch64 ;; \
        *) echo "Unsupported arch ${BUILD_ARCH}" >&2; exit 1 ;; \
    esac \
    && curl -fsSL -o /usr/local/bin/ttyd \
        "https://github.com/tsl0922/ttyd/releases/download/${TTYD_VERSION}/ttyd.${arch}" \
    && chmod +x /usr/local/bin/ttyd \
    && /usr/local/bin/ttyd --version

# The official, unmodified Claude Code (native installer from Anthropic).
RUN curl -fsSL https://claude.ai/install.sh | bash \
    && cp -L /root/.local/bin/claude /usr/local/bin/claude \
    && rm -rf /root/.local /root/.claude \
    && /usr/local/bin/claude --version

COPY bridge.py installer.py run.sh motd.sh /opt/butler/
RUN chmod +x /opt/butler/run.sh /opt/butler/motd.sh

CMD ["/opt/butler/run.sh"]
