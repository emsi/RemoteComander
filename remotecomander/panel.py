"""State and navigation independent of curses and connection management."""
from fnmatch import fnmatchcase

from .storage import child, parent, Entry, FileError


class Panel:
    def __init__(self, side, directory):
        self.side = side
        self.path = directory
        self.entries = []
        self.cursor = self.top = 0
        self.marked = set()
        self.ready = False

    @property
    def current(self):
        return self.entries[self.cursor] if self.entries else None

    @property
    def selection(self):
        if self.marked:
            return [e for e in self.entries if e.name in self.marked]
        return [self.current] if self.current and self.current.name != ".." else []

    def open(self, path, focus=None):
        if self.side is None:
            raise FileError("Next disconnected. Press 2 to connect.")
        path = self.side.resolve(path, self.path)
        rows = sorted(self.side.index(path).values(),
                      key=lambda x: (not x.directory, x.name.casefold(), x.name))
        if path != parent(path):
            rows.insert(0, Entry("..", "dir"))
        if self.path == path:
            if not focus and self.current:
                focus = self.current.name
            self.marked.intersection_update(e.name for e in rows)
        else:
            self.marked.clear()
            self.cursor = self.top = 0
        self.path, self.entries, self.ready = path, rows, True
        self.cursor = next((i for i, entry in enumerate(rows) if entry.name == focus),
                           min(self.cursor, max(0, len(rows)-1)))

    def enter(self):
        if self.current and self.current.directory:
            if self.current.name == "..":
                self.up()
            else:
                self.open(child(self.path, self.current.name))

    def up(self):
        if parent(self.path) != self.path:
            self.open(parent(self.path), self.path.rsplit("/", 1)[-1])

    def scroll(self, delta):
        self.cursor = max(0, min(len(self.entries)-1, self.cursor + delta))

    def toggle(self):
        if self.current and self.current.name != "..":
            self.marked.symmetric_difference_update([self.current.name])
        self.scroll(1)

    def mask(self, op, pattern="*"):
        names = {e.name for e in self.entries if e.name != ".."
                 and fnmatchcase(e.name.casefold(), pattern.casefold())}
        if op == "+":
            self.marked.update(names)
        elif op == "-":
            self.marked.difference_update(names)
        else:
            self.marked.symmetric_difference_update(names)

    def search(self, prefix):
        for offset in range(1, len(self.entries) + 1):
            i = (self.cursor + offset) % len(self.entries)
            if self.entries[i].name.casefold().startswith(prefix.casefold()):
                self.cursor = i
                return
        raise FileError("No matching name")
