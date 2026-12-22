"""Run from the checkout with python3 -m remotecomander."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import curses
import math
import os
from pathlib import Path
import re
import sys
import tempfile

from .app import Commander
from .storage import Demo, FileError, next_path


def main():
    parser = argparse.ArgumentParser(prog="remotecomander", description="RemoteComander · Linux ↔ ZX Spectrum Next via SPIServe")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--host", help="Pi hostname or IPv4 address, prompts for password")
    mode.add_argument("--demo", action="store_true", help="temporary sample drives, no network")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--user", default="root", help="AlpineNext dashboard user")
    parser.add_argument("--timeout", type=float, help="socket timeout in seconds (60, 300 for file replies)")
    parser.add_argument("--local", help="local start directory (default: current directory)")
    parser.add_argument("--drive", default="C:/", help="initial Next drive or path, e.g. D or D:/Games")
    args = parser.parse_args()
    if not 0 < args.port < 65536:
        parser.error("Use a valid port")
    if args.timeout is not None and not 0 < args.timeout < math.inf:
        parser.error("Use a positive, finite timeout")
    if re.fullmatch("[a-zA-Z]", args.drive):
        args.drive += ":/"
    elif not re.match("[a-zA-Z]:", args.drive):
        parser.error("--drive requires a drive letter or a path such as D:/Games")
    try:
        args.drive = next_path(args.drive)
    except FileError as exc:
        parser.error(str(exc))
    if args.demo and args.local:
        parser.error("--demo uses its own disposable local directory")
    if args.local and not os.path.isdir(os.path.expanduser(args.local)):
        parser.error("--local must point to a directory")
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        parser.error("Run in an interactive terminal")

    def start(win, demo):
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="pi") as worker:
            Commander(win, args, worker, demo).run()

    try:
        if args.demo:
            with tempfile.TemporaryDirectory(prefix="remotecomander-") as folder:
                root = Path(folder)
                example = root / "Local" / "MyGame"
                (example / "Levels").mkdir(parents=True)
                (example / "Levels/01.txt").write_text("First level\n")
                (example / "game.bas").write_text('10 PRINT "Hello, Next!"\n')
                (example.parent / "notes.txt").write_text("Select MyGame and press 5 to copy.\n")
                args.local = "/"
                curses.wrapper(start, Demo(root))
        else:
            args.local = os.path.abspath(os.path.expanduser(args.local or "."))
            curses.wrapper(start, None)
    except KeyboardInterrupt:
        return 130
    except curses.error as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
