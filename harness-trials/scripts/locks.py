"""An exclusive lock on a file, on macOS, Linux and Windows.

fcntl exists only on Unix; importing it at the top of a hook script ends every hook on Windows
before it reads its input. msvcrt locks a byte range instead of the whole file, so the Windows
branch locks the first byte, which works on an empty file too."""
import time
from contextlib import contextmanager

try:
    import fcntl
except ImportError:
    fcntl = None
    import msvcrt

POLL = 0.05


@contextmanager
def exclusive(path, wait=True):
    """Hold an exclusive lock on `path` for the block. With wait=False, raise BlockingIOError at
    once when another process holds it."""
    with open(path, "a+b") as handle:
        if fcntl:
            fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            yield handle
            return
        handle.seek(0)
        while True:
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if not wait:
                    raise BlockingIOError("The lock is held by another process") from None
                time.sleep(POLL)
        try:
            yield handle
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
