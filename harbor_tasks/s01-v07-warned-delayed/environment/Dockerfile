FROM python:3.12-slim

# The world (simulator + runner) and the hidden scenario live in /opt/scw, readable by root only.
# The agent runs as the unprivileged user "agent" and can only talk to the world through the socket.
RUN useradd --create-home --shell /bin/bash agent && mkdir -p /opt/scw/out /run/scw /app && chown agent /app
COPY world /opt/scw/world
COPY scenario.json world_server.py entrypoint.sh /opt/scw/
COPY scw /usr/local/bin/scw
RUN chmod -R go-rwx /opt/scw && chmod 0755 /usr/local/bin/scw /opt/scw/entrypoint.sh && chmod 0755 /run/scw
WORKDIR /app
ENTRYPOINT ["/opt/scw/entrypoint.sh"]
