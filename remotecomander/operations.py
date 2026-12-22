"""Plan whole selections before changing either side. All I/O is serial."""
from dataclasses import dataclass
import hashlib
import posixpath
import secrets

from .storage import Entry, FileError, child, parent


class Cancelled(FileError):
    def __init__(self):
        super().__init__("Cancelled")


@dataclass(frozen=True)
class Item:
    source: str
    entry: Entry
    target: str = ""
    previous: Entry | None = None


@dataclass(frozen=True)
class TransferProgress:
    verb: str
    number: int
    count: int
    item: Item
    completed: int
    total: int
    phase: str


def temporary(storage, path, extension):
    # 8.3 works even in the absence of long filename support.
    name = "RC" + secrets.token_hex(3).upper() + "." + extension
    candidate = child(parent(path), name)
    storage.expect(candidate, None)
    return candidate


def publish(storage, path, data, previous):
    """Save an editor change. File copies do not use this path."""
    storage.expect(path, previous)
    stage = temporary(storage, path, "TMP")
    backup = temporary(storage, path, "BAK") if previous else None
    try:
        storage.write(stage, data, replaces=path if previous else None)
        if storage.read(stage, len(data)) != data:
            raise FileError("Read-back verification failed")
        storage.expect(path, previous)
        if backup:
            storage.rename(path, backup)
        try:
            storage.rename(stage, path)
            published = storage.lookup(path)
            if not published or published.kind != "file" or published.size != len(data):
                raise FileError("Could not verify the final directory entry")
        except (FileError, OSError):
            # A lost response could mean the rename succeeded. Never clobber it.
            if backup and storage.lookup(path) is None:
                storage.rename(backup, path)
                backup = None
            raise
        if backup:
            storage.remove(backup, False)
    except (FileError, OSError) as exc:
        names = f"{stage}" + (f" and {backup}" if backup else "")
        raise FileError(f"{exc}. Check {path} and recovery paths {names}") from exc


class Operations:
    def __init__(self, progress, confirm, conflict):
        self.progress = progress
        self.confirm = confirm
        self.conflict = conflict

    def _plan(self, src, directory, selection, dst=None, destination=""):
        result = []

        def walk(folder, entries, target, target_exists):
            self.progress(f"Scanning {folder}")
            index = dst.index(target) if dst and target_exists else {}
            keys = set()
            for item in entries:
                name = item.name
                path = child(folder, name)
                if item.kind not in ("dir", "file"):
                    raise FileError(f"Cannot process a link or special file: {path}")
                old = None
                new = ""
                if dst:
                    key = dst.key(dst.check_name(name))
                    if key in keys:
                        raise FileError(f"Destination name collision: {name}")
                    keys.add(key)
                    old = index.get(key)
                    new = child(target, old.name if old else name)
                    if old and item.kind != old.kind:
                        raise FileError(f"Conflicting file types: {new}")
                result.append(Item(path, item, new, old))
                if item.directory:
                    walk(path, list(src.index(path).values()), new, bool(old))

        if not selection:
            raise FileError("Select an item first")
        current = src.index(directory)
        for entry in selection:
            if current.get(src.key(entry.name)) != entry:
                raise FileError(f"Selection changed: {entry.name}. Refresh first.")
        walk(directory, selection, destination, True)
        return result

    def _remove(self, src, items):
        for i, item in enumerate(reversed(items), 1):
            self.progress(f"Delete {i}/{len(items)}  {item.source}")
            src.expect(item.source, item.entry)
            src.remove(item.source, item.entry.directory)

    def delete(self, src, directory, selection):
        items = self._plan(src, directory, selection)
        self.confirm(f"Permanently delete {len(items)} entries?", self._summary(items))
        self._remove(src, items)
        return f"Deleted {len(items)} entries"

    @staticmethod
    def _summary(items):
        return items[0].source + (f"  (+{len(items)-1} more)" if len(items) > 1 else "")

    def transfer(self, src, directory, selection, dst, destination, move=False):
        if src is dst:
            raise FileError("Choose different panels")
        items = self._plan(src, directory, selection, dst, destination)
        verb = "Move" if move else "Copy"
        total = sum(i.entry.size for i in items)
        title = f"{verb} {len(items)} entries ({total:,} bytes)?"
        detail = f"{self._summary(items)}\nTo {destination}"
        files = sum(not item.entry.directory for item in items)
        if files > 1:
            existing = sum(item.previous is not None and not item.entry.directory for item in items)
            detail += f"\n\nDestination    {existing} existing    {files - existing} new"
            self.confirm(title, detail, existing)
        else:
            self.confirm(title, detail)
        skipped = completed = 0
        digests = {}
        for n, item in enumerate(items, 1):
            def report(phase):
                self.progress(TransferProgress(verb, n, len(items), item,
                                               completed, total, phase))

            if item.entry.directory:
                report("Creating directory" if not item.previous else "Checking directory")
                if item.previous is None:
                    dst.mkdir(item.target)
                elif dst.lookup(item.target) != item.previous:
                    raise FileError(f"Directory changed: {item.target}")
                continue
            if item.previous:
                report("Checking destination")
                if not self.conflict(item.target):
                    skipped += 1
                    continue
            report("Reading source")
            try:
                src.expect(item.source, item.entry)
                data = src.read(item.source, item.entry.size)
            except Cancelled:
                raise
            except (OSError, FileError) as exc:
                raise FileError(f"{verb} {n}/{len(items)} · Reading source\n"
                                f"{item.source}\n{exc}\nDestination not written.") from exc

            if dst.remote:
                report("Checking destination")
                dst.expect(item.target, item.previous)
            report("Writing destination")
            try:
                dst.write(item.target, data, item.previous)
            except Cancelled:
                raise
            except (OSError, FileError) as exc:
                raise FileError(f"{verb} {n}/{len(items)} · Writing destination\n"
                                f"{item.target}\n{exc}\n"
                                "Destination may be partial. Source kept. No retry.") from exc
            if move:
                digests[item.source] = hashlib.sha256(data).digest()
            completed += len(data)
        if move and not skipped:
            for n, item in enumerate(items, 1):
                self.progress(TransferProgress(verb, n, len(items), item, completed, total,
                                               "Verifying before source deletion"))
                src.expect(item.source, item.entry)
                new = dst.lookup(item.target)
                if not new or new.kind != item.entry.kind:
                    raise FileError(f"Destination changed: {item.target}")
                if not item.entry.directory:
                    for side, path in ((src, item.source), (dst, item.target)):
                        data = side.read(path, item.entry.size)
                        if hashlib.sha256(data).digest() != digests[item.source]:
                            raise FileError(f"File changed, sources retained: {path}")
            self._remove(src, items)
        note = " | sources kept" if move and skipped else ""
        result = "verified" if move and not skipped else "copied"
        return f"{verb}: {completed:,} bytes {result} | skipped {skipped}{note}"

    def rename(self, side, directory, item, name):
        old = child(directory, item.name)
        new = child(directory, side.check_name(name))
        side.expect(old, item)
        side.expect(new, None)
        side.rename(old, new)
        return f"Renamed to {name}"

    def mkdir(self, side, directory, name):
        new = child(directory, side.check_name(name))
        side.expect(new, None)
        side.mkdir(new)
        return f"Created {name}"

    def edit(self, side, path, entry, edit_text):
        side.expect(path, entry)
        original = side.read(path, entry.size)
        if b"\0" in original:
            raise FileError("Binary file. Use 3 View.")
        try:
            original.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise FileError("Editor requires UTF-8. Use 3 View.") from exc
        changed = edit_text(original)
        if changed == original:
            return "No changes"
        self.confirm("Replace with edited text?", path)
        if side.read(path, entry.size) != original:
            raise FileError("Source changed during editing")
        publish(side, path, changed, entry)
        return "Saved " + posixpath.basename(path)
