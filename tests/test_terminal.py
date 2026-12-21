"""Drive a real curses session in a private, disposable tmux server."""
from http.server import HTTPServer
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
from threading import Thread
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
        self.wait("Copy 4 entries")
        self.keys("y")
        self.wait("36 bytes verified")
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

    def test_terminal_to_http(self):
        for name in ("local", "C", "D"):
            (self.base / name).mkdir()
        (self.base / "local/test.bin").write_bytes(b"\x00\xffXYZ")
        server = self.enterContext(HTTPServer(("127.0.0.1", 0), Handler))
        server.base, server.calls, server.fail = self.base, [], None
        thread = Thread(target=server.serve_forever, args=(.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.start("--host", "127.0.0.1", "--port", str(server.server_port),
                   "--user", "test", "--local", str(self.base / "local"))
        self.wait("password")
        self.keys("test", "Enter")
        self.wait("SPIServe connected")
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
        self.wait("5 bytes verified")
        self.assertEqual((self.base / "D/test.bin").read_bytes(), b"\x00\xffXYZ")
        self.assertFalse((self.base / "C/test.bin").exists())
        self.keys("q")
        self.wait("EXIT-0")
