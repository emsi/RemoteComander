"""Drawing and modal input for the commander's terminal interface."""
import curses as c
from time import monotonic
import unicodedata as ud

from .operations import Cancelled

ENTER = ("\n", "\r", c.KEY_ENTER)
BACK = ("\x7f", "\b", c.KEY_BACKSPACE)
COMMANDS = ("1Local", "2Next", "3View", "4Edit", "5Copy", "6Move",
            "7MkDir", "8Delete", "9Rename", "0Menu")

# Foreground, background. Use the xterm color cube so a theme's bright blue
# and cyan cannot turn the text and its background into near-identical colors.
PALETTE_256 = {
    "base": (117, 18),      # sky blue on deep blue
    "dir": (231, 18),       # white on deep blue
    "marked": (227, 18),    # yellow on deep blue
    "focus": (16, 81),      # black on light blue
    "select": (16, 227),    # black on yellow
    "bar": (231, 16),       # white on black
    "warning": (231, 124),  # white on dark red
    "box": (16, 254),       # black on light gray
    "input": (231, 17),     # white on navy
    "title": (16, 87),      # black on bright cyan
}

# On basic terminals the user controls every color, including blue.
PALETTE_ANSI = {
    "base": (c.COLOR_CYAN, c.COLOR_BLACK),
    "dir": (c.COLOR_WHITE, c.COLOR_BLACK),
    "marked": (c.COLOR_YELLOW, c.COLOR_BLACK),
    "focus": (c.COLOR_BLACK, c.COLOR_CYAN),
    "select": (c.COLOR_BLACK, c.COLOR_YELLOW),
    "bar": (c.COLOR_WHITE, c.COLOR_BLACK),
    "warning": (c.COLOR_BLACK, c.COLOR_YELLOW),
    "box": (c.COLOR_BLACK, c.COLOR_WHITE),
    "input": (c.COLOR_WHITE, c.COLOR_BLACK),
    "title": (c.COLOR_WHITE, c.COLOR_BLACK),
}


def clean(text):
    return "".join(ch if ch.isprintable() else "?" for ch in str(text))


def width(s):
    return sum(0 if ud.combining(ch) else 1 + (ud.east_asian_width(ch) in "WF") for ch in s)


def fit(text, limit, tail=False):
    text = clean(text)
    if limit < 1:
        return ""
    if width(text) <= limit:
        return text
    parts = []
    left = limit - 1
    for ch in (reversed(text) if tail else text):
        left -= width(ch)
        if left < 0:
            break
        parts.append(ch)
    return "…" + "".join(reversed(parts)) if tail else "".join(parts) + "…"


def size(n):
    if n < 10000000:
        return str(n)
    for unit in "KMGT":
        n /= 1024
        if n < 10000:
            break
    return f"{n:.1f}{unit}"


class Screen:
    def __init__(self, win):
        self.win = win
        self.message = ""
        self.error = False
        self.mode = ""
        self.active = 0
        self.panels = []
        self.overwrite_remaining = None
        win.keypad(True)
        c.set_escdelay(40)
        try:
            c.curs_set(0)
        except c.error:
            pass
        self.colors = {}
        self.no_bold = set()
        colors = c.COLORS if c.has_colors() else 0
        # Direct RGB terminals can interpret indexed colors as packed RGB.
        palette = PALETTE_256 if colors == 256 else PALETTE_ANSI
        for i, (name, pair) in enumerate(palette.items(), 1):
            if colors >= 8 and c.COLOR_PAIRS > i:
                c.init_pair(i, *pair)
                self.colors[name] = c.color_pair(i)
                # Some themes render bold ANSI black as a much lighter gray.
                if pair[0] == c.COLOR_BLACK:
                    self.no_bold.add(name)
            else:
                self.colors[name] = c.A_REVERSE if name in ("focus", "select", "box") else 0
        self.win.bkgd(" ", self.colors["bar"])

    def put(self, y, x, text, color="base", limit=None, *, bold=False, tail=False):
        h, w = self.win.getmaxyx()
        if not (0 <= y < h and 0 <= x < w):
            return
        n = min(w-x, w if limit is None else limit)
        line = fit(text, n, tail)
        if n <= 0:
            return
        attr = self.colors[color]
        if bold and color not in self.no_bold:
            attr |= c.A_BOLD
        try:
            self.win.addstr(y, x, line + " " * (n-width(line)), attr)
        except c.error:
            pass  # Some curses builds signal ERR on the bottom right cell.

    def pane(self, index, x, w, height):
        panel = self.panels[index]
        active = self.active == index
        label = "LOCAL" if index == 0 else "NEXT"
        edge = "dir" if active else "base"
        title = f" {index+1} {label}  "
        self.put(1, x, "┌" + "─"*(w-2) + "┐", edge, w)
        self.put(1, x+2, title + fit(panel.path, w-6-len(title), True) + " ",
                 "focus" if active else "base", w-4, bold=active)
        for y in range(2, height):
            self.put(y, x, "│", edge, 1)
            self.put(y, x+1, "", "base", w-2)
            self.put(y, x+w-1, "│", edge, 1)
        self.put(2, x+1, "  Name", "marked", w-13, bold=True)
        self.put(2, x+w-12, "│      Size", "marked", 11, bold=True)
        body = height - 5
        panel.top = min(panel.top, panel.cursor, max(0, len(panel.entries)-body))
        panel.top = max(panel.top, panel.cursor-body+1)
        if not panel.entries:
            line = "Empty directory" if panel.ready else "2  Connect to Pi"
            if panel.side and not panel.ready:
                line = "R  Retry   P  Start SPIServe"
            self.put(4, x+3, line, "dir", w-6)
        for i, entry in enumerate(panel.entries[panel.top:panel.top+body], panel.top):
            y = 3 + i-panel.top
            selected = entry.name in panel.marked
            current = active and panel.cursor == i
            color = "dir" if entry.directory else "base"
            if selected:
                color = "marked"
            if current:
                color = "select" if selected else "focus"
            prefix = ("*" if selected else " ") + ("/" if entry.directory else " ")
            self.put(y, x+1, prefix + entry.name, color, w-13, bold=selected or current)
            value = "<DIR>" if entry.directory else size(entry.size)
            if entry.kind == "special":
                value = "<LINK/IO>"
            self.put(y, x+w-12, f"│{value:>10}", color, 11, bold=selected or current)
        self.put(height-2, x, "├"+"─"*(w-2)+"┤", edge, w)
        if panel.marked:
            total = sum(e.size for e in panel.selection)
            summary = f" {len(panel.marked)} marked   {total:,} B"
        else:
            count = sum(e.kind == "file" for e in panel.entries)
            dirs = sum(e.directory and e.name != ".." for e in panel.entries)
            summary = (f" {count} file{'s' if count != 1 else ''}   "
                       f"{dirs} dir{'s' if dirs != 1 else ''}   "
                       f"{sum(e.size for e in panel.entries):,} B")
        self.put(height-1, x+1, summary, "marked" if panel.marked else "dir", w-2)
        self.put(height, x, "└"+"─"*(w-2)+"┘", edge, w)

    def draw(self, refresh=True):
        h, w = self.win.getmaxyx()
        self.win.erase()
        if h < 24 or w < 80:
            self.put(0, 0, "Resize to at least 80 × 24. Q quits.", "warning")
            self.win.refresh()
            return
        self.put(0, 0, " RemoteComander ", "title", 17, bold=True)
        self.put(0, 17, f" {self.mode}", "focus", w-51)
        self.put(0, w-34, "D Drive  R Refresh  H Help  Q Quit", "focus", 34)
        self.pane(0, 0, w//2, h-4)
        self.pane(1, w//2, w-w//2, h-4)
        current = self.panels[self.active].current
        self.put(h-3, 0, " " + (current.name if current else ""), "bar")
        self.put(h-2, 0, " " + (self.message or "Tab Switch   Space Mark   G Go to   S Search   +/- Mask   * Invert"),
                 "warning" if self.error else "bar", bold=self.error)
        for i, entry in enumerate(COMMANDS):
            x = i*w//10
            self.put(h-1, x, entry[0], "bar", 1, bold=True)
            self.put(h-1, x+1, entry[1:], "focus", (i+1)*w//10-x-1)
        if refresh:
            self.win.refresh()

    def transfer_window(self, job, start, activity=None, stopping=False):
        self.draw(refresh=False)
        h, w = self.win.getmaxyx()
        if h < 24 or w < 80:
            return
        y, x, n = self.box(f"{job.verb}  {job.number}/{job.count}", 14, 76)
        now = monotonic()
        elapsed = int(now - start)
        item = job.item

        def line(row, text, style="box"):
            self.put(y+row, x, text, style, n)

        def bar(row, value, total):
            length = n-7
            fill = min(length, value*length//total) if total else 0
            percent = f"{min(100, value*100//total):3d}%" if total else "  --"
            line(row, "█"*fill + "░"*(length-fill) + "   " + percent, "input")

        line(0, "From  " + fit(item.source, n-6, tail=True))
        line(1, "To    " + fit(item.target, n-6, tail=True))
        # After the HTTP body is sent the Pi gives us only a final result.
        # Keep the completed byte count separate from this unmeasured wait.
        waiting = activity is not None and activity.step.startswith("Waiting")
        sent = activity is not None and activity.action == "upload" and (
            waiting or activity.done == item.entry.size > 0)
        if sent or (waiting and activity.action == "download"):
            line(3, "Pi → Next SD card" if sent else "Next SD card → Pi", "title")
            label = "Sent to Pi" if sent else "Requested from Next"
            line(4, f"{label}    {item.entry.size:,} bytes")
            line(5, "The Pi reports only the final result of the card operation.")
            message = "Waiting for write confirmation" if sent else "Waiting for file data"
            line(6, f"{message}    {now-activity.updated:.1f}s    Socket limit {activity.limit:g}s")
            pulse = "▒▓████▓▒"
            travel = n - len(pulse)
            offset = travel - abs(int((now - activity.started) * 20) % (2 * travel) - travel)
            line(7, "░"*offset + pulse + "░"*(travel-offset), "input")
        else:
            line(3, f"{job.phase}    {item.entry.size:,} bytes", "title")
            if activity:
                busy = "◐◓◑◒"[int(now*5) % 4]
                line(4, f"{busy} {activity.step}  ({activity.action})")
                line(5, f"Request {now-activity.started:.1f}s    Idle {now-activity.updated:.1f}s    "
                        f"Socket limit {activity.limit:g}s")
                if activity.action in ("upload", "download") and activity.size:
                    label = "Sent to Pi" if activity.action == "upload" else "Received from Pi"
                    line(6, f"{label}    {activity.done:,} / {activity.size:,} bytes")
                    bar(7, activity.done, activity.size)
        line(9, f"Confirmed    {job.completed:,} / {job.total:,} bytes")
        bar(10, job.completed, job.total)
        line(11, f"Elapsed    {elapsed//60:02d}:{elapsed%60:02d}")
        line(13, "Stop requested · waiting for the current request" if stopping
             else "Esc  Stop between steps", "focus")
        self.win.refresh()

    def box(self, title, rows, requested=66):
        h, w = self.win.getmaxyx()
        n = min(w-2, requested)
        x, y = (w-n)//2, max(0, (h-rows-2)//2)
        if n < 12:
            return 0, 0, 1
        self.put(y, x, "┌"+"─"*(n-2)+"┐", "box", n)
        title = fit(" "+title+" ", n-4)
        self.put(y, x+(n-width(title))//2, title, "title", width(title), bold=True)
        for i in range(1, rows+1):
            self.put(y+i, x, "│"+" "*(n-2)+"│", "box", n)
        self.put(y+rows+1, x, "└"+"─"*(n-2)+"┘", "box", n)
        return y+1, x+2, n-4

    def choice(self, title, detail, hint, keys):
        top = 0
        while True:
            self.draw()
            height, columns = self.win.getmaxyx()
            if height < 24 or columns < 80:
                if self.win.get_wch() == "\x1b":
                    raise Cancelled()
                continue
            rows = wrapped(detail, 62)
            shown = min(len(rows), height-6)
            top = max(0, min(top, len(rows)-shown))
            y, x, w = self.box(title, shown+3)
            for i, line in enumerate(rows[top:top+shown]):
                self.put(y+i+1, x, line, "box", w)
            if shown < len(rows):
                self.put(y+shown+1, x, f"↑/↓ Scroll  {top+1}–{top+shown}/{len(rows)}", "box", w)
            self.put(y+shown+2, x, hint, "focus", w, bold=True)
            k = self.win.get_wch()
            top += {c.KEY_UP: -1, c.KEY_DOWN: 1, c.KEY_NPAGE: shown, c.KEY_PPAGE: -shown}.get(k, 0)
            if isinstance(k, str) and k.lower() in keys:
                return k.lower()
            if k == "\x1b" or k in ENTER:
                raise Cancelled()

    def confirm(self, title, detail, existing=0):
        if existing:
            key = self.choice(title, detail,
                              " Y Ask Each   A Overwrite All   S Skip All   N/Esc Cancel",
                              ("y", "a", "s", "n"))
            if key in ("a", "s"):
                self.overwrite_remaining = key == "a"
        else:
            key = self.choice(title, detail, " Y Yes    N No    Esc Cancel", ("y", "n"))
        if key == "n":
            raise Cancelled()

    def conflict(self, path):
        if self.overwrite_remaining is not None:
            return self.overwrite_remaining
        key = self.choice("File already exists", path + '\n\n"All" applies to this transfer only.',
                          " O Overwrite  A Overwrite All  S Skip  N Skip All  Esc Cancel",
                          ("o", "a", "s", "n"))
        overwrite = key in ("o", "a")
        if key in ("a", "n"):
            self.overwrite_remaining = overwrite
        return overwrite

    def ask(self, title, default="", password=False):
        value = default
        while True:
            self.draw()
            y, x, width_ = self.box(title, 5)
            visible = "*" * len(value) if password else value
            self.put(y+1, x, fit(visible, width_-1, True) + "▌", "input", width_)
            self.put(y+3, x, "Enter Accept    Ctrl+U Clear    Esc Cancel", "box", width_)
            k = self.win.get_wch()
            if k in ENTER:
                if value:
                    return value
            elif k in BACK:
                value = value[:-1]
            elif k == "\x15":
                value = ""
            elif k == "\x1b":
                raise Cancelled()
            elif isinstance(k, str) and k.isprintable():
                value += k

    def page(self, title, lines, menu=False):
        top = left = 0
        while True:
            self.draw()
            h, w = self.win.getmaxyx()
            height = max(1, min(h-7, max(3, len(lines))))
            y, x, n = self.box(title, height+2, w-4 if not menu else 68)
            top = max(0, min(top, len(lines)-height))
            for i, line in enumerate(lines[top:top+height]):
                self.put(y+i, x, line[left:], "box", n)
            hint = "Press a command key or Esc" if menu else "Arrows Scroll    PgUp/PgDn    Esc Close"
            self.put(y+height+1, x, hint, "focus", n)
            key = self.win.get_wch()
            if key == "\x1b" or key in ENTER:
                return
            if menu and isinstance(key, str):
                return key
            if key in ("q", "Q"):
                return
            if key == c.KEY_LEFT:
                left = max(0, left-8)
            elif key == c.KEY_RIGHT:
                left += 8
            else:
                top += {c.KEY_UP: -1, c.KEY_DOWN: 1, c.KEY_NPAGE: height,
                        c.KEY_PPAGE: -height, c.KEY_HOME: -len(lines),
                        c.KEY_END: len(lines)}.get(key, 0)


def wrapped(detail, columns):
    """Keep long filenames and repeated spaces visible in confirmations."""
    rows = []
    for line in detail.split("\n"):
        row, used = "", 0
        for ch in clean(line):
            cells = width(ch)
            if used + cells > columns:
                rows.append(row)
                row, used = "", 0
            row += ch
            used += cells
        rows.append(row)
    return rows
