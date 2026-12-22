from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from remotecomander.operations import Cancelled, Operations, TransferProgress, publish
from remotecomander.panel import Panel
from remotecomander.storage import Demo, FileError, Local, SampleLocal, next_path, parent


def cancel(*_):
    raise Cancelled()


def snapshot(root):
    return {f.relative_to(root): (None if f.is_dir() else f.read_bytes())
            for f in root.rglob("*")}


class TreeTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.base / "source"
        self.source.mkdir()
        self.local = Local()
        self.next = Demo(self.base)
        self.progress = []
        self.ops = Operations(self.progress.append, lambda *_: None, lambda _: True)
        self.pane = Panel(self.local, str(self.source))

    def send(self, move=False):
        self.pane.open(str(self.source))
        self.pane.mask("+")
        return self.ops.transfer(self.local, self.pane.path, self.pane.selection,
                                 self.next, "D:/", move)

    def test_round_trip(self):
        level = self.source / "Space Trip/Levels"
        level.mkdir(parents=True)
        (level / "01.bin").write_bytes(bytes(range(256)) * 29)
        (level / "00.empty").touch()
        (level / "No files").mkdir()
        (self.source / "game.nex").write_bytes(b"NextV1.2")
        (self.source / ".hidden").touch()
        self.send()
        out = self.base / "download"
        out.mkdir()
        names = {p.name for p in self.source.iterdir()}
        items = [e for e in self.next.list("D:/") if e.name in names]
        self.ops.transfer(self.next, "D:/", items, self.local, str(out))
        self.assertEqual(snapshot(out), snapshot(self.source))
        self.assertFalse((self.base / "C/Space Trip").exists())
        phases = {p.phase for p in self.progress if isinstance(p, TransferProgress)}
        self.assertTrue({"Reading source", "Writing destination"} <= phases)

    def test_collision_preflight(self):
        for name in ("Game", "GAME"):
            (self.source / name).touch()
        before = snapshot(self.base)
        with self.assertRaisesRegex(FileError, "collision"):
            self.send(move=True)
        self.assertEqual(before, snapshot(self.base))

    def test_link_preflight(self):
        (self.source / "dir").mkdir()
        (self.source / "dir/loop").symlink_to(self.source)
        with self.assertRaisesRegex(FileError, "special"):
            self.send()
        self.assertFalse((self.base / "D/dir").exists())

    def test_skip_preserves_all_move_sources(self):
        (self.source / "notes.txt").write_text("new")
        (self.source / "other").touch()
        before = snapshot(self.source)
        self.ops.conflict = lambda _: False
        self.assertIn("sources kept", self.send(move=True))
        self.assertEqual(before, snapshot(self.source))
        self.assertNotEqual((self.base / "D/NOTES.TXT").read_text(), "new")
        self.assertTrue((self.base / "D/other").is_file())

    def test_cancel_before_copy_or_delete(self):
        (self.source / "notes.txt").write_text("new")
        before = snapshot(self.base)
        self.ops.confirm = cancel
        with self.assertRaises(Cancelled):
            self.send()
        with self.assertRaises(Cancelled):
            self.ops.delete(self.local, self.pane.path, self.pane.selection)
        self.assertEqual(before, snapshot(self.base))

    def test_cancel_during_move(self):
        (self.source / "a").touch()
        (self.source / "b").touch()
        def stop_at_second(step):
            if isinstance(step, TransferProgress) and step.number == 2:
                cancel()

        self.ops.progress = stop_at_second
        with self.assertRaises(Cancelled):
            self.send(True)
        self.assertEqual(len(list(self.source.iterdir())), 2)

    def test_merge_and_move(self):
        (self.source / "notes.txt").write_text("updated")
        (self.source / "Backups/empty").mkdir(parents=True)
        (self.base / "D/Backups/prior").touch()
        self.send(True)
        self.assertFalse(list(self.source.iterdir()))
        self.assertEqual((self.base / "D/NOTES.TXT").read_text(), "updated")
        self.assertTrue((self.base / "D/Backups/prior").exists())
        self.assertTrue((self.base / "D/Backups/empty").is_dir())
        self.assertFalse(list((self.base / "D").glob("RC*")))

    def test_direct_local_overwrite(self):
        target = self.source / "NOTES.TXT"
        target.write_bytes(b"longer original" * 10)
        before = target.stat().st_ino
        entry = self.next.lookup("D:/NOTES.TXT")
        self.ops.transfer(self.next, "D:/", [entry], self.local, str(self.source))
        self.assertEqual(target.read_bytes(), (self.base / "D/NOTES.TXT").read_bytes())
        self.assertEqual(target.stat().st_ino, before)
        self.assertEqual(list(self.source.iterdir()), [target])

    def test_bad_readback(self):
        (self.source / "NOTES.TXT").write_text("new")
        with patch.object(self.next, "read", return_value=b"zzz"):
            with self.assertRaisesRegex(FileError, "sources retained"):
                self.send(True)
        self.assertEqual((self.base / "D/NOTES.TXT").read_bytes(), b"new")
        self.assertTrue((self.source / "NOTES.TXT").exists())

    def test_failed_publish_rolls_back(self):
        old = self.next.lookup("D:/NOTES.TXT")
        before = (self.base / "D/NOTES.TXT").read_bytes()
        rename = self.next.rename

        def fail_stage(src, dest):
            if src.endswith(".TMP"):
                raise OSError("failed rename")
            rename(src, dest)

        with patch.object(self.next, "rename", side_effect=fail_stage):
            with self.assertRaisesRegex(FileError, "failed rename"):
                publish(self.next, "D:/NOTES.TXT", b"new", old)
        self.assertEqual((self.base / "D/NOTES.TXT").read_bytes(), before)

    def test_local_replacement_permissions(self):
        path = self.source / "script"
        publish(self.local, str(path), b"old", None)
        self.assertEqual(path.stat().st_mode & 0o077, 0)
        path.chmod(0o750)
        publish(self.local, str(path), b"new", self.local.lookup(str(path)))
        self.assertEqual(path.stat().st_mode & 0o777, 0o750)
        self.assertEqual(path.read_bytes(), b"new")

    def test_unconfirmed_final_name_restores_backup(self):
        path = self.source / "file"
        path.write_bytes(b"old")
        rename = self.local.rename

        def drop_stage(src, dest):
            if not src.endswith(".TMP"):
                rename(src, dest)

        with patch.object(self.local, "rename", side_effect=drop_stage):
            with self.assertRaisesRegex(FileError, "final directory entry"):
                publish(self.local, str(path), b"new", self.local.lookup(str(path)))
        self.assertEqual(path.read_bytes(), b"old")
        self.assertEqual(next(self.source.glob("RC*.TMP")).read_bytes(), b"new")

    def test_remote_operations(self):
        self.ops.mkdir(self.next, "D:/", "Try")
        item = self.next.lookup("D:/Try")
        self.ops.rename(self.next, "D:/", item, "Trial")
        with self.assertRaises(FileError):
            self.ops.mkdir(self.next, "D:/", "../outside")
        (self.base / "D/Trial/child").touch()
        self.ops.delete(self.next, "D:/", [self.next.lookup("D:/Trial")])
        self.assertFalse((self.base / "D/Trial").exists())
        self.ops.edit(self.next, "D:/NOTES.TXT", self.next.lookup("D:/NOTES.TXT"),
                      lambda old: b"edited")
        self.assertEqual((self.base / "D/NOTES.TXT").read_bytes(), b"edited")

    def test_drive_navigation(self):
        pane = Panel(self.next, "C:/")
        pane.open("C:/")
        self.assertEqual(parent("C:/"), "C:/")
        self.assertEqual(parent("D:/Demo"), "D:/")
        self.assertEqual(next_path("../../", "D:/Demo"), "D:/")
        self.assertEqual(next_path("d:\\Games"), "D:/Games")
        self.assertNotIn("..", [e.name for e in pane.entries])
        pane.search("GaM")
        pane.enter()
        pane.up()
        self.assertEqual(pane.current.name, "Games")
        pane.open("d:")
        pane.mask("+", "*.txt")
        self.assertEqual(pane.marked, {"NOTES.TXT"})
        pane.mask("*")
        self.assertEqual(pane.marked, {"Backups"})
        with self.assertRaises(OSError):
            pane.open("Z:/")
        self.assertEqual((pane.path, pane.marked), ("D:/", {"Backups"}))
        pane.open("C:/")
        self.assertFalse(pane.marked)

    def test_virtual_local_root(self):
        panel = Panel(SampleLocal(self.source), "/")
        panel.open("/../../")
        self.assertEqual(panel.path, "/")
        self.assertEqual(panel.entries, [])
