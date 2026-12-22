"""Filesystem interface. Remote paths are always drive-qualified."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import posixpath
import re
import stat


class FileError(Exception):
    """Operation failed without ending the UI session."""


def component(name: str, *, next_name: bool = False) -> str:
    if (not name or name in (".", "..") or "/" in name
            or any(ord(char) < 32 or ord(char) == 127 for char in name)):
        raise FileError(f"Invalid name: {name!r}")
    if next_name and (any(c in name for c in r'\:*?"<>|') or name.endswith((" ", "."))):
        raise FileError(f"Invalid Next name: {name!r}")
    return name


def child(directory: str, name: str) -> str:
    return posixpath.join(directory, component(name))


def parent(path: str) -> str:
    if re.fullmatch(r"[A-Za-z]:/[^/]*", path):
        return path[:3]
    return posixpath.dirname(path) or "/"


def next_path(value: str, current: str = "C:/") -> str:
    value = value.replace("\\", "/")
    if re.match("[a-zA-Z]:", value):
        drive, rest = value[0].upper(), value[2:] or "/"
        if not rest.startswith("/"):
            raise FileError("Use a full Next path such as D:/Games")
    else:
        drive = current[0]
        rest = posixpath.join(current[2:], value)
    parts = []
    for part in rest.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
        else:
            parts.append(component(part, next_name=True))
    return f"{drive}:/" + "/".join(parts)


@dataclass(frozen=True)
class Entry:
    name: str
    kind: str
    size: int = 0
    stamp: tuple = ()

    @property
    def directory(self):
        return self.kind == "dir"


class Storage:
    remote = False

    def resolve(self, value, current):
        if self.remote:
            return next_path(value, current)
        return os.path.realpath(os.path.join(current, os.path.expanduser(value)))

    def key(self, name):
        return name.casefold() if self.remote else name

    def index(self, directory):
        result = {}
        for entry in self.list(directory):
            k = self.key(entry.name)
            if k in result:
                raise FileError(f"Ambiguous names in {directory}: {entry.name}")
            result[k] = entry
        return result

    def lookup(self, path):
        return self.index(parent(path)).get(self.key(posixpath.basename(path)))

    def expect(self, path, entry):
        if self.lookup(path) != entry:
            raise FileError(f"Directory changed. Refresh first: {path}")

    def check_name(self, name):
        return component(name, next_name=self.remote)

    def list(self, directory):
        raise NotImplementedError

    def read(self, path, size):
        raise NotImplementedError

    def write(self, path, data, previous=None, *, replaces=None):
        raise NotImplementedError

    def mkdir(self, path):
        raise NotImplementedError

    def rename(self, old, new):
        raise NotImplementedError

    def remove(self, path, directory):
        raise NotImplementedError


class Local(Storage):
    def native(self, path):
        return Path(path)

    def list(self, directory):
        result = []
        with os.scandir(self.native(directory)) as items:
            for item in items:
                st = item.stat(follow_symlinks=False)
                if stat.S_ISDIR(st.st_mode):
                    result.append(Entry(item.name, "dir", stamp=(st.st_dev, st.st_ino)))
                elif stat.S_ISREG(st.st_mode):
                    result.append(Entry(item.name, "file", st.st_size,
                                        (st.st_dev, st.st_ino, st.st_mtime_ns)))
                else:
                    result.append(Entry(item.name, "special"))
        return result

    def read(self, path, size):
        def regular_only(name, flags):
            return os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)

        with open(self.native(path), "rb", opener=regular_only) as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise FileError(f"Not a regular file: {path}")
            data = stream.read()
        if len(data) != size:
            raise FileError(f"Size changed while reading {path}")
        return data

    def write(self, path, data, previous=None, *, replaces=None):
        def regular(name, flags):
            return os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)

        # Check the opened file before truncating an approved overwrite.
        with open(self.native(path), "r+b" if previous else "xb", opener=regular) as stream:
            if previous:
                st = os.fstat(stream.fileno())
                if (not stat.S_ISREG(st.st_mode) or st.st_size != previous.size
                        or (st.st_dev, st.st_ino, st.st_mtime_ns) != previous.stamp):
                    raise FileError(f"Destination changed: {path}")
                stream.truncate(0)
            stream.write(data)
            stream.flush()
            if replaces:
                # Carry over ordinary permissions, never setuid or setgid.
                mode = self.native(replaces).lstat().st_mode & 0o777
                os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())

    def mkdir(self, path):
        self.native(path).mkdir()

    def rename(self, old, new):
        if os.path.lexists(self.native(new)):
            raise FileError(f"Already exists: {new}")
        self.native(old).rename(self.native(new))

    def remove(self, path, directory):
        target = self.native(path)
        target.rmdir() if directory else target.unlink()


class SampleLocal(Local):
    """Use a virtual / for the demo so moving up cannot reach real files."""

    def __init__(self, base: Path):
        self.base = base

    def resolve(self, value, current):
        return "/" + posixpath.normpath(posixpath.join(current, value)).lstrip("/")

    def native(self, path):
        cur = self.base
        for part in path.split("/"):
            if part:
                cur = cur / component(part)
                if cur.is_symlink():
                    raise FileError("Demo links are disabled")
        return cur


class Demo(Local):
    """Disposable drive roots with no transport or hardware dependencies."""
    remote = True

    def __init__(self, base: Path):
        self.base = base
        for drive in ("C", "D"):
            (base / drive).mkdir()
        (base / "C/Games").mkdir()
        (base / "C/Demos").mkdir()
        (base / "D/Backups").mkdir()
        (base / "C/Games/README.TXT").write_text("Welcome to the Spectrum Next!\n")
        (base / "D/NOTES.TXT").write_text("Spare card, drive D.\n")

    def native(self, path):
        if next_path(path) != path:
            raise FileError(f"Invalid demo path: {path}")
        cur = self.base / path[0]
        for part in path[3:].split("/"):
            if part:
                cur = cur / part
                if cur.is_symlink():
                    raise FileError("Demo links are disabled")
        return cur
