FROM python:3.12-slim

# Node for stock Pi (copied from the official Node image, no apt needed).
COPY --from=node:22-slim /usr/local/bin/node /usr/local/bin/node

RUN useradd --create-home --shell /bin/bash agent && mkdir -p /opt/agent /opt/scw/out /run/scw /app && chown agent /app

# Agent side: the harness modules, the pinned Pi, the relays and the driver. Readable by the agent user.
# Pi's packages (agent/harness/pi/node_modules) are installed from the committed lockfile by the build script, not at image build,
# so the image build needs no network for npm.
COPY agent /opt/agent
RUN chmod -R a+rX /opt/agent

# World side: simulator, hidden scenario, root-only. The agent user can only reach it through /run/scw/mcp.sock.
COPY world /opt/scw
RUN chmod -R go-rwx /opt/scw && chmod 0755 /run/scw && chmod 0755 /opt/scw/entrypoint.sh
WORKDIR /app
ENTRYPOINT ["/opt/scw/entrypoint.sh"]
