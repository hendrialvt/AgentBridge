"""Process-owned local locks shared by the CLI and dashboard."""

import os
from time import sleep


def replace_local_file(source, destination):
    for attempt in range(8):
        try:
            source.replace(destination)
            return
        except PermissionError:
            # On Windows a concurrent reader can briefly prevent replacement.
            if os.name != "nt" or attempt == 7:
                raise
            sleep(0.02)


class Lease:
    def __init__(self, path):
        self.path = path
        self.file = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        stream = self.path.open("a+b")
        try:
            stream.seek(0, os.SEEK_END)
            if not stream.tell():
                stream.write(b"\0")
                stream.flush()
            stream.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            stream.close()
            if exc.errno not in (11, 13, 36):
                raise
            return False
        self.file = stream
        return True

    def __exit__(self, *exc):
        if self.file is not None:
            self.file.close()
