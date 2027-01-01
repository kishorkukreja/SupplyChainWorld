"""Save Pi's own session files out of the container before it is removed (issue #168).

Pi keeps its session as text files under its session folder. The container is torn down after each episode, so without this the
record of what Pi and the model actually did (for example a loop) is gone. This copies those text files into the folder Harbor
keeps (/logs/agent/pi_session), with the run token and anything shaped like a key removed first.

Rules, all enforced here and tested:
 - it never raises: a failed save is written into the summary and the episode goes on;
 - text files only, regular files only (no links out of the folder), at most MAX_FILES files and MAX_BYTES bytes in total;
 - the run token, key-shaped strings and bearer headers are replaced before anything is written;
 - nothing from the world, the checker or the scenario is read: the caller passes only Pi's session folder."""
import json
import os
import re

MAX_FILES = 400
MAX_BYTES = 30 * 1024 * 1024
MAX_FILE_BYTES = 8 * 1024 * 1024
KEY_SHAPES = re.compile(r'(sk-[A-Za-z0-9_-]{16,}|nvapi-[A-Za-z0-9_-]{8,}|Bearer\s+[A-Za-z0-9._~+/=-]{12,})')
REMOVED = '[removed]'


def scrub(text, token):
    if token and len(token) >= 6:
        text = text.replace(token, REMOVED)
    return KEY_SHAPES.sub(REMOVED, text)


def save_session(session_dir, out_dir, token=None):
    """Copy Pi's text session files from session_dir into out_dir. Returns a summary dict; never raises."""
    summary = {'saved_files': 0, 'saved_bytes': 0, 'skipped': [], 'error': None}
    try:
        if not session_dir or not os.path.isdir(session_dir):
            summary['error'] = 'no session folder'
            return summary
        root = os.path.realpath(session_dir)
        os.makedirs(out_dir, exist_ok=True)
        for base, dirs, files in os.walk(root, followlinks=False):
            dirs.sort()
            for name in sorted(files):
                path = os.path.join(base, name)
                rel = os.path.relpath(path, root)
                if os.path.islink(path) or not os.path.isfile(path):
                    summary['skipped'].append([rel, 'not a regular file'])
                    continue
                if summary['saved_files'] >= MAX_FILES:
                    summary['skipped'].append([rel, 'file limit'])
                    continue
                try:
                    size = os.path.getsize(path)
                    if size > MAX_FILE_BYTES or summary['saved_bytes'] + size > MAX_BYTES:
                        summary['skipped'].append([rel, 'size limit'])
                        continue
                    with open(path, 'rb') as fh:
                        raw = fh.read()
                    text = scrub(raw.decode('utf-8'), token)
                except (OSError, UnicodeDecodeError) as exc:
                    summary['skipped'].append([rel, type(exc).__name__])
                    continue
                dest = os.path.join(out_dir, rel)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, 'w') as fh:
                    fh.write(text)
                summary['saved_files'] += 1
                summary['saved_bytes'] += len(text.encode('utf-8'))
    except Exception as exc:            # a failed save must never cost the episode its record
        summary['error'] = '%s: %s' % (type(exc).__name__, str(exc)[:200])
    summary['skipped'] = summary['skipped'][:50]
    try:
        with open(os.path.join(out_dir, '..', 'session_saved.json'), 'w') as fh:
            json.dump(summary, fh)
    except Exception:
        pass
    return summary
