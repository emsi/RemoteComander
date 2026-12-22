"""Drive a real curses session in a private, disposable tmux server."""
from http.server import HTTPServer
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
from threading import Event, Thread
import time
import unittest

from tests.test_spi import Handler


@unittest.skipUnless(shutil.which("tmux"), "optional tmux not installed")
class TerminalTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.tmux = ["tmux", "-S", str(self.base / "ui.sock"), "-f", "/dev/null"]
        self.addCleanup(self.cmd, "kill-server", check=False)

    def cmd(self, *args, check=True):
        return subprocess.run([*self.tmux, *args], check=check, capture_output=True,
                              text=True, timeout=5).stdout

    def start(self, *args):
        command = shlex.join([sys.executable, "-B", "-m", "remotecomander", *args])
        self.cmd("new-session", "-d", "-x", "80", "-y", "24", "-s", "app",
                 command + '; echo EXIT-$?; sleep 3')

    def keys(self, *seq):
        self.cmd("send-keys", "-t", "app", *seq)

    def wait(self, needle):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            screen = self.cmd("capture-pane", "-pt", "app")
            if needle in screen:
                return screen
            time.sleep(.04)
        self.fail(f"Missing {needle!r} in\n{screen}")

    def test_demo_controls(self):
        self.start("--demo")
        self.assertIn("Q Quit", self.wait("/MyGame"))
        self.keys("Space")
        self.wait("1 marked")
        self.keys("5")
        screen = self.wait("Copy 4 entries")
        self.assertIn("0 existing    2 new", screen)
        self.assertIn("Y Yes", screen)
        self.assertNotIn("Overwrite All", screen)
        self.keys("y")
        self.wait("36 bytes copied")
        self.keys("2", "End", "Enter")
        self.wait("C:/MyGame")
        self.keys("End", "3")
        self.wait('PRINT "Hello, Next!"')
        self.keys("Escape", "BSpace", "d", "d", "Enter")
        self.wait("D:/")
        self.keys("7", "New123", "Enter")
        self.wait("/New123")
        self.keys("s", "New", "Enter", "9", "C-u", "New456", "Enter")
        self.wait("/New456")
        self.keys("s", "New", "Enter", "8")
        self.wait("Permanently delete")
        self.keys("n")
        self.assertIn("New456", self.wait("Cancelled"))
        self.keys("8")
        self.wait("Permanently delete")
        self.keys("y")
        self.wait("Deleted 1")
        self.keys("0")
        self.wait("Commands")
        self.keys("Escape")
        self.cmd("resize-window", "-t", "app", "-x", "60", "-y", "18")
        self.wait("Resize to at least")
        self.cmd("resize-window", "-t", "app", "-x", "100", "-y", "30")
        self.wait("D:/")
        self.keys("q")
        self.wait("EXIT-0")

    def connect(self, timeout=5):
        for name in ("local", "C", "D"):
            (self.base / name).mkdir()
        (self.base / "local/test.bin").write_bytes(b"\x00\xffXYZ")
        server = self.enterContext(HTTPServer(("127.0.0.1", 0), Handler))
        server.base, server.calls, server.fail = self.base, [], None
        thread = Thread(target=server.serve_forever, args=(.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.start("--host", "127.0.0.1", "--port", str(server.server_port), "--timeout", str(timeout),
                   "--user", "test", "--local", str(self.base / "local"))
        self.wait("password")
        self.keys("test", "Enter")
        self.wait("SPIServe connected")
        return server

    def test_terminal_to_http(self):
        server = self.connect()
        self.keys("p")
        self.wait("Next RAM")
        self.keys("n")
        self.wait("Cancelled")
        self.assertFalse(any(op == "status" for _, op, _ in server.calls))
        self.keys("d", "D", "Enter")
        self.wait("Next drive D:")
        self.keys("1", "End", "5")
        self.wait("Copy 1 entries")
        self.keys("y")
        self.wait("5 bytes copied")
        self.assertEqual((self.base / "D/test.bin").read_bytes(), b"\x00\xffXYZ")
        self.assertFalse((self.base / "C/test.bin").exists())
        self.keys("q")
        self.wait("EXIT-0")

    def test_marked_files_offer_bulk_choices_before_any_upload(self):
        server = self.connect()
        local, card = self.base / "local", self.base / "C"
        (local / "a-new.bin").write_bytes(b"first")
        (local / "b.bin").write_bytes(b"second")
        (local / "unmarked.bin").write_bytes(b"leave")
        for name in ("b.bin", "test.bin", "unmarked.bin"):
            (card / name).write_bytes(b"old")

        self.keys("r", "Home", "Down", "Space", "Space", "Space")
        self.wait("3 marked")
        self.keys("5")
        screen = self.wait("Copy 3 entries")
        self.assertIn("2 existing", screen)
        self.assertIn("1 new", screen)
        self.assertIn("A Overwrite All", screen)
        self.assertIn("S Skip All", screen)
        self.assertIn("N/Esc Cancel", screen)
        self.assertFalse(any(op == "upload" for _, op, _ in server.calls))
        self.keys("n")
        self.wait("Cancelled")
        self.assertFalse((card / "a-new.bin").exists())

        self.keys("5")
        self.wait("Copy 3 entries")
        self.keys("s")
        self.wait("5 bytes copied | skipped 2")
        self.assertEqual((card / "a-new.bin").read_bytes(), b"first")
        self.assertEqual((card / "b.bin").read_bytes(), b"old")
        self.assertEqual((card / "test.bin").read_bytes(), b"old")

        self.keys("Home", "Down", "Space", "Space", "Space", "5")
        self.wait("3 existing")
        self.keys("A")
        self.wait("16 bytes copied | skipped 0")
        for name in ("a-new.bin", "b.bin", "test.bin"):
            self.assertEqual((card / name).read_bytes(), (local / name).read_bytes())
        self.assertEqual((card / "unmarked.bin").read_bytes(), b"old")
        self.assertEqual([op for _, op, _ in server.calls if op != "list"], ["upload"] * 4)
        self.keys("q")
        self.wait("EXIT-0")

    def test_conflict_choices_are_scoped_to_one_transfer(self):
        server = self.connect()
        local, card = self.base / "local", self.base / "C"
        for root in (local, card):
            (root / "Levels").mkdir()
        (local / "Levels/map.bin").write_bytes(b"new")
        (local / "fresh.bin").write_bytes(b"fresh")
        (card / "Levels/map.bin").write_bytes(b"old")
        (card / "test.bin").write_bytes(b"old")
        self.keys("r", "*", "6")
        screen = self.wait("Move 4 entries")
        self.assertIn("2 existing    1 new", screen)
        self.assertIn("Y Ask Each", screen)
        self.keys("y")
        screen = self.wait("File already exists")
        self.assertIn("A Overwrite All  S Skip  N Skip All  Esc Cancel", screen)
        self.keys("N")
        self.wait("skipped 2 | sources kept")
        self.assertEqual((card / "fresh.bin").read_bytes(), b"fresh")
        self.assertEqual((card / "Levels/map.bin").read_bytes(), b"old")
        self.assertEqual((card / "test.bin").read_bytes(), b"old")
        self.assertTrue((local / "fresh.bin").exists())

        self.keys("*", "5")
        self.wait("Copy 4 entries")
        self.keys("y")
        self.wait("File already exists")
        self.keys("a")
        self.wait("13 bytes copied | skipped 0")
        for path in ("Levels/map.bin", "test.bin", "fresh.bin"):
            self.assertEqual((card / path).read_bytes(), (local / path).read_bytes())

        self.keys("*", "5")
        self.wait("Copy 4 entries")
        self.keys("y")
        self.wait("C:/Levels/map.bin")
        self.keys("s")
        self.wait("C:/fresh.bin")
        self.keys("o")
        self.wait("C:/test.bin")
        self.keys("Escape")
        self.wait("Cancelled")
        self.assertEqual([op for _, op, _ in server.calls if op != "list"], ["upload"] * 5)
        self.keys("q")
        self.wait("EXIT-0")

    def test_overwrite_all_resets_after_error_before_download(self):
        server = self.connect()
        (self.base / "C/test.bin").write_bytes(b"old")
        server.upload = lambda handler, *_: handler.send({"error": "Upload failed"})
        self.keys("End", "5")
        self.wait("Copy 1 entries")
        self.keys("y")
        self.wait("File already exists")
        self.keys("A")
        self.wait("Upload failed")
        self.keys("Escape", "2", "r")
        self.wait("Refreshed")
        self.keys("End", "5")
        self.wait("Copy 1 entries")
        self.keys("y")
        self.wait("File already exists")
        self.keys("n")
        self.wait("skipped 1")
        self.assertEqual((self.base / "local/test.bin").read_bytes(), b"\x00\xffXYZ")
        self.keys("q")
        self.wait("EXIT-0")

    def test_upload_waits_for_each_card_confirmation(self):
        server = self.connect()
        (self.base / "local/other.bin").write_bytes(b"first")
        self.keys("1", "r", "*")
        self.wait("2 marked")
        replies = {"other.bin": Event(), "test.bin": Event()}
        for event in replies.values():
            self.addCleanup(event.set)

        def delayed(handler, path, data):
            path.write_bytes(data)
            replies[path.name].wait(5)
            handler.send({"ok": True, "size": len(data)})

        server.upload = delayed
        self.keys("5")
        self.wait("Copy 2 entries")
        self.keys("y")
        first = self.wait("Waiting for write confirmation")
        self.assertIn("Confirmed    0 / 10 bytes", first)
        self.assertNotIn("100%", first)
        pulse = next(line for line in first.splitlines() if "▒▓████▓▒" in line)
        self.wait("Elapsed    00:01")
        later = self.wait("Waiting for write confirmation")
        self.assertNotIn(pulse, later)
        self.assertIn("Confirmed    0 / 10 bytes", later)

        replies["other.bin"].set()
        self.wait("Copy  2/2")
        second = self.wait("Waiting for write confirmation")
        self.assertIn("Confirmed    5 / 10 bytes", second)
        self.assertIn("50%", second)
        self.assertNotIn("100%", second)
        replies["test.bin"].set()
        self.wait("10 bytes copied")
        self.assertEqual([op for _, op, _ in server.calls if op != "list"],
                         ["upload", "upload"])
        self.keys("q")
        self.wait("EXIT-0")

    def test_stop_during_slow_upload(self):
        server = self.connect()
        (self.base / "local/other.bin").write_bytes(b"second")
        self.keys("1", "r", "*")
        self.wait("2 marked")

        def slow(handler, path, data):
            path.write_bytes(data)
            handler.send_response(200)
            handler.send_header("Content-Type", "application/json")
            handler.end_headers()
            time.sleep(.8)
            handler.wfile.write(b'{"ok":true,"size":6}')

        server.upload = slow
        self.keys("5")
        self.wait("Copy 2 entries")
        self.keys("y")
        screen = self.wait("Waiting for write confirmation")
        self.assertIn("Pi → Next SD card", screen)
        self.assertNotIn("100%", screen)
        self.keys("Escape")
        self.wait("Stop requested")
        self.wait("Cancelled")
        self.assertEqual((self.base / "C/other.bin").read_bytes(), b"second")
        self.assertFalse((self.base / "C/test.bin").exists())
        self.keys("q")
        self.wait("EXIT-0")

    def test_download_progress(self):
        server = self.connect()
        data = bytes(range(256)) * 256
        (self.base / "C/Disk.adf").write_bytes(data)
        ready = Event()
        self.addCleanup(ready.set)

        def slow(handler, data):
            ready.wait(5)
            handler.send_response(200)
            handler.send_header("Content-Type", "application/octet-stream")
            handler.send_header("Content-Length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data[:32768])
            time.sleep(.8)
            handler.wfile.write(data[32768:])

        server.download = slow
        self.keys("2", "r", "5")
        self.wait("Copy 1 entries")
        self.keys("y")
        screen = self.wait("Waiting for file data")
        self.assertIn("Next SD card → Pi", screen)
        self.assertIn("▒▓████▓▒", screen)
        ready.set()
        screen = self.wait("Received from Pi    32,768 / 65,536 bytes")
        self.assertIn("50%", screen)
        self.wait("65,536 bytes copied")
        self.assertEqual((self.base / "local/Disk.adf").read_bytes(), data)
        self.assertEqual([x[1] for x in server.calls if x[1] != "list"], ["download"])
        self.keys("q")
        self.wait("EXIT-0")

    def test_partial_upload_during_timeout(self):
        server = self.connect(timeout=1.6)
        target = self.base / "C/test.bin"
        target.write_bytes(b"original")

        def partial(handler, path, data):
            path.write_bytes(data[:2])
            time.sleep(2)

        server.upload = partial
        self.keys("1", "End", "5")
        self.wait("Copy 1 entries")
        self.keys("y")
        self.wait("File already exists")
        self.keys("o")
        screen = self.wait("Waiting for write confirmation")
        self.assertIn("Copy  1/1", screen)
        self.assertIn("C:/test.bin", screen)
        self.assertIn("Sent to Pi", screen)
        self.assertNotIn("100%", screen)
        self.assertIn("Confirmed    0 / 5 bytes", screen)
        self.cmd("resize-window", "-t", "app", "-x", "100", "-y", "27")
        self.assertIn("Elapsed    00:01", self.wait("Elapsed    00:01"))
        screen = self.wait("Timed out")
        for text in ("upload", "1.6s", "5 / 5 bytes sent to Pi", "Destination may be partial"):
            self.assertIn(text, screen)
        self.assertNotIn(".TMP", screen)
        self.assertNotIn(".BAK", screen)
        self.assertEqual(target.read_bytes(), b"\x00\xff")
        self.assertEqual((self.base / "local/test.bin").read_bytes(), b"\x00\xffXYZ")
        self.assertEqual([x[1] for x in server.calls if x[1] != "list"], ["upload"])
        self.assertEqual(server.calls[-1][1], "upload")
        self.keys("Escape", "q")
        self.wait("EXIT-0")
