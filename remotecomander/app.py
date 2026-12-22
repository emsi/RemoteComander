"""RemoteComander key dispatch and connection lifecycle."""
from concurrent.futures import wait
import curses as c
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
from time import monotonic

from .operations import Cancelled, Operations, TransferProgress
from .panel import Panel
from .screen import BACK, ENTER, Screen, wrapped
from .spi import AuthenticationError, SPI
from .storage import FileError, Local, SampleLocal, child


KEYS = """1 Local panel                  2 Next panel
3 View text / hex              4 Edit UTF-8 text
5 Copy to other panel          6 Move to other panel
7 Make directory               8 Delete selection
9 Rename current               0 Command menu
D Select Next drive            G Go to path
R Refresh / retry              S Find name prefix
N Connect / change Pi          P Start SPIServe (asks first)
Tab Switch panes               Space / Insert Mark and advance
+ Mark wildcard                - Unmark wildcard   * Invert
Enter Open / view              Backspace or Del Parent
Arrows, Home, End, PgUp, PgDn  Navigate
Esc Cancel / stop between files                 H Help   Q Quit""".splitlines()


def text_lines(data):
    if b"\0" not in data:
        try:
            return data.decode("utf-8").expandtabs(4).splitlines()
        except UnicodeDecodeError:
            pass
    return [f"{i:08X}  {data[i:i+16].hex(' '):47}  "
            + "".join(chr(b) if 32 <= b < 127 else "." for b in data[i:i+16])
            for i in range(0, len(data), 16)]


class Commander(Screen):
    def __init__(self, win, args, worker, demo=None):
        super().__init__(win)
        self.args = args
        self.worker = worker
        self.job = None
        self.stopping = False
        self.demo = demo is not None
        local = SampleLocal(demo.base / "Local") if self.demo else Local()
        self.panels = [Panel(local, args.local), Panel(demo, args.drive)]
        self.ops = Operations(self.progress, self.confirm, self.conflict)
        self.running = True
        self.mode = "DEMO • temporary drives" if self.demo else "SPI offline"

    def run(self):
        self.refresh(self.panels[0])
        if self.demo:
            self.refresh(self.panels[1])
        elif self.args.host:
            self.attempt(self.connect)
        while self.running:
            self.draw()
            key = self.win.get_wch()
            if key == c.KEY_RESIZE:
                continue
            h, w = self.win.getmaxyx()
            if (h < 24 or w < 80) and key not in ("q", "Q"):
                continue
            self.message = ""
            self.error = False
            self.attempt(lambda: self.dispatch(key))

    def attempt(self, action):
        try:
            action()
        except Cancelled:
            self.message = "Cancelled. Already completed changes remain."
        except (OSError, ValueError, FileError, c.error) as exc:
            self.error = True
            self.message = str(exc).split("\n", 1)[0]
            hint = "2 then R to refresh the Next once the Pi is idle" if (
                self.panels[1].side and not self.panels[1].ready) else "R Refresh   H Help"
            self.page("Operation failed", wrapped(str(exc), 72) + ["", hint])

    def run_request(self, device, operation):
        """SPI work runs serially on one worker. Only this thread touches curses."""
        if self.job and self.stopping:
            raise Cancelled()
        previous = self.message
        future = self.worker.submit(operation)
        while not wait([future], timeout=0.1).done:
            activity = device.activity
            if self.job:
                self.transfer_window(self.job, self.started, activity, self.stopping)
                self.poll_stop()
            elif activity:
                self.message = (f"{activity.step} ({activity.action})  "
                                f"{monotonic()-activity.started:.1f}s  "
                                f"Socket limit {activity.limit:g}s")
                self.draw()
        self.message = previous
        return future.result()

    def poll_stop(self):
        self.win.nodelay(True)
        try:
            while True:
                try:
                    k = self.win.get_wch()
                except c.error:
                    break
                if k == "\x1b":
                    self.stopping = True
        finally:
            self.win.nodelay(False)

    def progress(self, step):
        if isinstance(step, TransferProgress):
            if self.job is None:
                self.started = monotonic()
            self.job = step
            self.message = ""
            self.transfer_window(step, self.started)
        else:
            self.job = None
            self.message = step
            self.draw()
        self.poll_stop()
        if self.stopping:
            self.stopping = False
            raise Cancelled()

    def refresh(self, pane):
        if not pane.side:
            return
        try:
            pane.open(pane.path)
        except (FileError, OSError) as exc:
            pane.ready = False
            self.message = f"Refresh failed: {exc}"
            self.error = True

    def connect(self, change=False):
        if self.demo:
            raise FileError("Start without --demo to connect to a real Pi")
        host = self.args.host
        if not host or change:
            host = self.ask("Pi hostname or IPv4 address", host or "").strip()
        if not host or any(t in host for t in (":", "/", "@", " ")):
            raise FileError("Enter only a host. Set the port with --port.")
        password = self.ask(f"AlpineNext password · {self.args.user}@{host}", password=True)
        device = SPI(host, self.args.user, password, self.args.port, self.args.timeout, self.run_request)
        del password
        self.message = f"Listing {self.args.drive} on {host}…"
        self.draw()
        candidate = Panel(device, self.args.drive)
        try:
            candidate.open(self.args.drive)
        except AuthenticationError:
            raise
        except (FileError, OSError) as exc:
            if not self.panels[1].ready:
                self.panels[1] = candidate
                self.active = 1
                self.mode = f"SPI pending · {host}"
                self.args.host = host
            else:
                raise FileError(f"{exc}\nKept the previous connection. Press N to try again.") from exc
            raise FileError(f"{exc}\nRun .spiserv on the Next. Check the drive. "
                            "Press P for the Pi start action or R to retry.") from exc
        self.panels[1] = candidate
        self.mode = f"SPI · {host}"
        self.args.host = host
        self.message = "SPIServe connected"

    def require_target(self):
        if not self.panels[1].side:
            self.connect()
        return self.panels[1]

    def start_server(self):
        if self.demo:
            raise FileError("The demo has no Pi")
        pane = self.require_target()
        self.confirm("Check or start SPIServe?", "If ping fails the Pi may push code into Next RAM. "
                     "Start .spiserv on the Next first. Do not proceed during a program.")
        self.progress("Waiting for SPIServe…")
        pane.side.start()
        pane.open(pane.path)
        self.mode = f"SPI · {self.args.host}"
        self.message = "SPIServe ready"

    def drive(self):
        pane = self.require_target()
        letter = self.ask("Next drive · C or D or another letter").upper().rstrip(":")
        if len(letter) != 1 or letter not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            raise FileError("Enter a single drive letter")
        self.message = f"Opening {letter}:/"
        self.draw()
        pane.open(letter + ":/")
        self.active = 1
        if not self.demo:
            self.mode = f"SPI · {self.args.host}"
        self.message = f"Next drive {letter}:"

    def edit_text(self, original):
        editor = shlex.split(os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi")
        if not editor:
            raise FileError("Set VISUAL or EDITOR to a terminal editor")
        with tempfile.TemporaryDirectory(prefix="remotecomander-") as folder:
            temp = Path(folder) / "document.txt"
            temp.write_bytes(original)
            c.def_prog_mode()
            c.endwin()
            try:
                result = subprocess.run([*editor, str(temp)], check=False)
            finally:
                c.reset_prog_mode()
                self.win.clear()
                self.draw()
            if result.returncode:
                raise FileError(f"Editor exited with status {result.returncode}")
            changed = temp.read_bytes()
            changed.decode("utf-8")
            return changed

    def modify(self, key, src, dst):
        if not src.ready:
            raise FileError("Refresh the active panel first")
        if key in ("5", "6") and not dst.ready:
            raise FileError("Connect and refresh the other panel first")
        item = src.current
        if key in ("4", "9") and (not item or item.name == ".."):
            raise FileError("Select an item first")
        changed = [src]
        try:
            if key in ("5", "6"):
                changed.append(dst)
                result = self.ops.transfer(src.side, src.path, src.selection,
                                           dst.side, dst.path, move=key == "6")
            elif key == "7":
                result = self.ops.mkdir(src.side, src.path, self.ask("New directory"))
            elif key == "8":
                result = self.ops.delete(src.side, src.path, src.selection)
            elif key == "9":
                result = self.ops.rename(src.side, src.path, item, self.ask("New name", item.name))
            else:
                if item.kind != "file":
                    raise FileError("Select a regular file")
                result = self.ops.edit(src.side, child(src.path, item.name), item, self.edit_text)
            src.marked.clear()
            self.message = result
        except (FileError, OSError) as exc:
            # A failed exchange may still be running on the Pi. Never stall
            # the error dialog behind another SPI request or retry a write.
            if not isinstance(exc, Cancelled):
                for pane in changed:
                    if isinstance(pane.side, SPI):
                        pane.ready = False
                changed = [p for p in changed if not isinstance(p.side, SPI)]
            raise
        finally:
            self.overwrite_remaining = None
            self.job = None
            self.stopping = False
            for pane in changed:
                self.refresh(pane)

    def dispatch(self, key):
        if isinstance(key, str):
            key = key.lower()
        src, dst = self.panels[self.active], self.panels[1-self.active]
        step = self.win.getmaxyx()[0]-9
        moves = {c.KEY_UP: -1, c.KEY_DOWN: 1, c.KEY_PPAGE: -step, c.KEY_NPAGE: step,
                 c.KEY_HOME: -len(src.entries), c.KEY_END: len(src.entries)}
        if key == "q":
            self.running = False
        elif key in ("1", "2", "\t"):
            self.active = 1-self.active if key == "\t" else int(key)-1
            if self.active and not self.panels[1].side:
                self.connect()
        elif key == "0":
            action = self.page("Commands", KEYS, menu=True)
            if action and action != "0":
                self.dispatch(action)
        elif key in ("?", "h"):
            self.page("Keys · RemoteComander", KEYS)
        elif key == "n":
            self.connect(change=True)
        elif key == "p":
            self.start_server()
        elif key == "d":
            self.drive()
        elif key == "r":
            if self.active and not src.side:
                self.connect()
            else:
                src.open(src.path)
                self.message = "Refreshed"
                if self.active and not self.demo:
                    self.mode = f"SPI · {self.args.host}"
        elif key == "g":
            src.open(self.ask("Go to directory", src.path))
        elif key in moves:
            src.scroll(moves[key])
        elif key in (*BACK, c.KEY_DC):
            src.up()
        elif key in (" ", c.KEY_IC):
            src.toggle()
        elif key in ("+", "-", "*"):
            src.mask(key, "*" if key == "*" else self.ask("Wildcard mask", "*"))
        elif key == "s":
            src.search(self.ask("Find name starting with"))
        elif key in ("4", "5", "6", "7", "8", "9"):
            self.modify(key, src, dst)
        elif key in (*ENTER, "3") and src.current:
            if src.current.directory:
                src.enter()
            elif src.current.kind == "file":
                path = child(src.path, src.current.name)
                self.message = "Reading " + path
                self.draw()
                src.side.expect(path, src.current)
                data = src.side.read(path, src.current.size)
                self.page(f"{src.current.name} · {len(data):,} bytes", text_lines(data))
                self.message = ""
            else:
                raise FileError("Links and special files cannot be opened")
