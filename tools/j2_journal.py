"""Durable local snapshots and write-once execution evidence for the J2 runner."""

import hashlib
import json
import os
from pathlib import Path
import tempfile


def json_digest(data):
    encoded = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def write_text(path, text, *, exclusive=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    fd, temporary = tempfile.mkstemp(prefix='.' + path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        if exclusive:
            os.link(temporary, path)  # Refuse to overwrite even if another writer races us.
        else:
            os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)


def write_json(path, data, *, exclusive=False):
    write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + '\n', exclusive=exclusive)
