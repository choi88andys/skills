"""Local file operations for the CSV adapter. Only the adapter supplies relative paths."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import secrets
import stat

import learning

MAX_BYTES = learning.MAX_CHARS * 4


def identity(info):
    return [info.st_dev, info.st_ino]


@contextmanager
def folder(root, parts=(), create=False):
    """Pin each directory without following links, including during cleanup."""
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW") or Path(root).resolve(strict=True) != Path(root):
        raise ValueError("Require a local POSIX project without symlinks")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    try:
        for part in parts:
            if part in ("", ".", "..") or "/" in part:
                raise ValueError("Invalid directory")
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def snapshot(fd, name):
    """Reject aliases, special files, oversized data and concurrent modifications."""
    handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(handle, "rb") as stream:
        info = os.fstat(handle)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BYTES:
            raise ValueError("Require one bounded regular file")
        data = stream.read(MAX_BYTES + 1)
        end = os.fstat(handle)
        if len(data) != info.st_size or end.st_ctime_ns != info.st_ctime_ns:
            raise ValueError("File changed during read")
    return data.decode("utf-8"), [*identity(info), info.st_mtime_ns, hashlib.sha256(data).hexdigest()]


def absent(fd, name):
    try:
        os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise FileExistsError("Destination already exists: " + name)


def publish(fd, name, text, mode=0o600):
    """An exclusive hard link publishes complete bytes or loses to another creator."""
    tmp = ".sih-" + secrets.token_hex(16)
    handle = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=fd)
    try:
        with os.fdopen(handle, "wb") as stream:
            data = text.encode("utf-8")
            os.fchmod(handle, mode)
            stream.write(data)
            stream.flush()
            os.fsync(handle)
            info = os.fstat(handle)
        os.link(tmp, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
    finally:
        os.unlink(tmp, dir_fd=fd)
    return [*identity(info), info.st_mtime_ns, hashlib.sha256(data).hexdigest()]


def remove(root, path, stamp):
    """Remove only a file still matching the original creation receipt."""
    relative = Path(path)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("Invalid recovery path")
    with folder(root, relative.parts[:-1]) as fd:
        try:
            _, current = snapshot(fd, relative.name)
        except FileNotFoundError:
            return
        if current != stamp:
            raise ValueError("Edited or replaced file preserved: " + path)
        # An editor can atomically replace the public name after the first read. Move
        # the entry aside, then verify the actual object we would unlink, never its successor.
        held = ".sih-undo-" + secrets.token_hex(16)
        os.rename(relative.name, held, src_dir_fd=fd, dst_dir_fd=fd)
        try:
            if snapshot(fd, held)[1] != stamp:
                raise ValueError("Concurrent edit preserved: " + path)
        except (ValueError, OSError):
            try:
                os.link(held, relative.name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
            except OSError as exc:
                raise ValueError(f"Concurrent change. Recover {relative.with_name(held)}") from exc
            os.unlink(held, dir_fd=fd)
            raise
        os.unlink(held, dir_fd=fd)
