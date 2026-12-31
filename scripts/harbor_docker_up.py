"""Make sure the Docker daemon is up before an episode, and start it if it is not.

In the cloud sandbox nothing keeps `dockerd` running: it is started by hand and it has gone away between turns (twice in one afternoon, 2026-12-31;
the first log was overwritten, so the cause is not proven; the likely one is that it was a child of a tool call's process group and was reaped when
that call or turn ended). This starts it in its own session (`setsid`), detached from the caller, with an append-only log, and waits until
`docker info` answers. It touches nothing but the daemon: no image, container or network is removed.

`ensure_docker()` returns 'up' (already running) or 'started'; it raises DockerUnavailable if the daemon cannot be brought up in `wait_sec`.
Run it as a script for a one-line status.
"""
import os
import shutil
import subprocess
import sys
import time

LOG = os.environ.get('SCW_DOCKERD_LOG', '/tmp/dockerd.log')


class DockerUnavailable(RuntimeError):
    pass


def docker_answers(run=subprocess.run):
    try:
        return run(['docker', 'info'], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def ensure_docker(wait_sec=90, run=subprocess.run, popen=subprocess.Popen, sleep=time.sleep, which=shutil.which):
    if docker_answers(run):
        return 'up'
    dockerd = which('dockerd')
    if not dockerd:
        raise DockerUnavailable('docker answers no and dockerd is not installed here')
    with open(LOG, 'ab') as log:
        popen([dockerd], stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)      # own session: not reaped with the caller
    for _ in range(max(1, int(wait_sec / 2))):
        sleep(2)
        if docker_answers(run):
            return 'started'
    raise DockerUnavailable('dockerd was started but docker did not answer within %d s (see %s)' % (wait_sec, LOG))


if __name__ == '__main__':
    print(ensure_docker())
