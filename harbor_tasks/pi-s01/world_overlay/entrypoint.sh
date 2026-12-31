#!/bin/sh
# Start the world daemon as root in the background, wait for its socket, then run the container command.
setsid python3 /opt/scw/world_daemon.py >/opt/scw/daemon.log 2>&1 &
i=0
while [ ! -S /run/scw/mcp.sock ] && [ "$i" -lt 100 ]; do sleep 0.1; i=$((i+1)); done
exec "$@"
