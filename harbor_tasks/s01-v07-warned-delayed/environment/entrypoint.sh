#!/bin/sh
# Start the world server as root in the background, wait for its socket, then run the container command.
setsid python3 /opt/scw/world_server.py >/opt/scw/server.log 2>&1 &
i=0
while [ ! -S /run/scw/world.sock ] && [ "$i" -lt 100 ]; do sleep 0.1; i=$((i+1)); done
exec "$@"
