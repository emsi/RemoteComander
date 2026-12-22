"""Loopback HTTP contract based on AlpineNext 0.5.8's spifs CGI."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import tempfile
from threading import Thread, get_ident
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
import unittest
from urllib.parse import parse_qsl, urlsplit

from remotecomander.operations import Operations
from remotecomander.spi import SPI, AuthenticationError
from remotecomander.storage import FileError, Local


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, data, status=200, cookie=False):
        self.send_response(status)
        if cookie:
            self.send_header("Set-Cookie", "csrf=0abcDEF1; SameSite=Strict; Path=/")
        if isinstance(data, bytes):
            self.send_header("Content-Type", "application/octet-stream")
        else:
            self.send_header("Content-Type", "application/json")
            data = json.dumps(data).encode()
        self.end_headers()
        self.wfile.write(data)

    def serve(self):
        path, query = urlsplit(self.path).path, dict(parse_qsl(urlsplit(self.path).query))
        if self.headers.get("Authorization") != "Basic dGVzdDp0ZXN0":
            return self.send({}, 401)
        if path == "/cgi-bin/csrf":
            return self.send({}, cookie=True)
        if path != "/cgi-bin/spifs":
            return self.send({}, 404)
        if self.headers.get("Cookie") != "csrf=0abcDEF1" or query.pop("_csrf", "") != "0abcDEF1":
            return self.send({}, 403)
        op = query.pop("action")
        self.server.calls.append((self.command, op, query))
        if self.server.fail:
            return self.send(self.server.fail)
        if op == "status":
            return self.send({"running": True, "mode": "spi"})
        if not all(name.startswith(("C:/", "D:/")) and ".." not in name.split("/")
                   for name in query.values()):
            return self.send({"error": "Require valid drive-qualified paths"})
        files = {arg: self.server.base / value[0] / value[3:] for arg, value in query.items()}
        try:
            if op == "list":
                rows = [{"type": "dir", "name": "..", "size": 0}]
                for item in files["path"].iterdir():
                    rows.append(dict(type="dir" if item.is_dir() else "file",
                                     name=item.name, size=item.stat().st_size))
                return self.send({"entries": rows})
            if op == "upload":
                if self.command != "POST" or self.headers.get_content_type() != "application/octet-stream":
                    return self.send({}, 400)
                data = self.rfile.read(int(self.headers["Content-Length"]))
                hook = getattr(self.server, "upload", None)
                if hook:
                    return hook(self, files["name"], data)
                files["name"].write_bytes(data)
                return self.send({"ok": True, "size": len(data), "name": query["name"]})
            if op == "download":
                data = files["file"].read_bytes()
                hook = getattr(self.server, "download", None)
                if hook:
                    return hook(self, data)
                return self.send(data or {"error": "Download failed"})
            if op == "mkdir":
                files["name"].mkdir()
            elif op == "rmdir":
                files["name"].rmdir()
            elif op == "delete":
                files["file"].unlink()
            elif op == "rename":
                files["file"].rename(files["dest"])
            else:
                return self.send({"error": "Unknown command"})
            self.send({"ok": True})
        except (KeyError, OSError):
            self.send({"error": "File operation failed"})

    do_GET = serve
    do_POST = serve


class SPITests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for folder in ("C", "D", "local", "out"):
            (self.base / folder).mkdir()
        server = self.enterContext(HTTPServer(("127.0.0.1", 0), Handler))
        self.server = server
        server.base = self.base
        server.calls = []
        server.fail = None
        thread = Thread(target=server.serve_forever, args=(.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.spi = SPI("127.0.0.1", "test", "test", server.server_port, 2)

    def test_round_trip(self):
        local = self.base / "local"
        name = "Game #1 + 2"
        directory = local / name
        directory.mkdir()
        (directory / "empty").touch()
        (directory / "Levels").mkdir()
        data = bytes(range(256)) * 30
        (directory / "Levels/100% & 7.bin").write_bytes(data)
        ops = Operations(lambda _: None, lambda *_: None, lambda _: True)
        ops.transfer(Local(), str(local), Local().list(local), self.spi, "D:/")
        self.assertEqual(self.spi.list("C:/"), [])
        self.assertEqual([e.name for e in self.spi.list("D:/")], [name])
        out = self.base / "out"
        ops.transfer(self.spi, "D:/", self.spi.list("D:/"), Local(), str(out), move=True)
        self.assertEqual((out / name / "Levels/100% & 7.bin").read_bytes(), data)
        self.assertEqual((out / name / "empty").read_bytes(), b"")
        self.assertEqual(self.spi.list("D:/"), [])
        actions = {op for _, op, _ in self.server.calls}
        self.assertEqual(actions, {"list", "download", "upload", "delete", "rmdir", "mkdir"})
        self.assertFalse(any(args.get("file", "").endswith("/empty") and op=="download"
                             for _, op, args in self.server.calls))

    def test_direct_overwrite(self):
        filename = "Deuteros-Saves.extended.adf"
        data = bytes(range(256)) * 4097
        (self.base / "D" / filename).write_bytes(b"old")
        source = self.base / "local" / filename
        source.write_bytes(data)
        ops = Operations(lambda _: None, lambda *_: None, lambda _: True)
        ops.transfer(Local(), str(source.parent), Local().list(source.parent), self.spi, "D:/")
        changes = [call for call in self.server.calls if call[1] != "list"]
        self.assertEqual(changes, [("POST", "upload", {"name": "D:/" + filename})])
        self.assertEqual(source.read_bytes(), data)
        self.assertEqual((self.base / "D" / filename).read_bytes(), data)

    def test_pi_error_after_partial_write(self):
        def fail(handler, path, data):
            path.write_bytes(data[:55])
            handler.send({"error": "Upload failed", "code": 7})

        self.server.upload = fail
        source = self.base / "local/test.adf"
        source.write_bytes(b"A"*128)
        ops = Operations(lambda _: None, lambda *_: None, lambda _: True)
        with self.assertRaises(FileError) as error:
            ops.transfer(Local(), str(source.parent), Local().list(source.parent), self.spi, "D:/")
        for text in ("D:/test.adf", "Upload failed", "Error code: 7",
                     "128 bytes sent", "Card byte count unknown", "partial"):
            self.assertIn(text, str(error.exception))
        self.assertEqual((self.base / "D/test.adf").read_bytes(), b"A"*55)
        self.assertEqual(source.read_bytes(), b"A"*128)
        self.assertEqual([op for _, op, _ in self.server.calls if op != "list"], ["upload"])

    def test_http_runs_on_a_single_worker(self):
        from remotecomander.app import Commander
        worker = self.enterContext(ThreadPoolExecutor(max_workers=1))
        ui_thread = get_ident()
        threads = set()
        commander = Commander.__new__(Commander)
        commander.worker = worker
        commander.job = None
        commander.message = ""
        commander.draw = lambda: None
        self.spi.run_request = commander.run_request
        request = self.spi._http

        def record(*args):
            threads.add(get_ident())
            return request(*args)

        with patch.object(self.spi, "_http", record):
            self.spi.list("C:/")
            self.spi.write("C:/A", b"test")
            self.spi.read("C:/A", 4)
            self.spi.rename("C:/A", "C:/B")
            self.spi.remove("C:/B", False)
        self.assertEqual(len(threads), 1)
        self.assertNotIn(ui_thread, threads)

    def test_error_and_wrong_drive(self):
        self.server.fail = {"path": "C:/", "entries": []}
        with self.assertRaises(FileError):
            self.spi.list("D:/")
        for reply in [{"error": "Run .spiserv"}, {"ok": True},
                      {"entries": [{"type": [], "name": "x"}]},
                      {"entries": [{"type": "file", "name": "a/b", "size": 8}]}]:
            self.server.fail = reply
            with self.assertRaises(FileError):
                self.spi.list("D:/")
        with self.assertRaises(FileError):
            self.spi.read("C:/no.bin", 2)
        self.assertNotIn("status", [op for _,op,_ in self.server.calls])

    def test_explicit_push(self):
        self.spi.start()
        self.assertEqual(self.server.calls, [("GET", "status", {})])

    def test_credentials(self):
        bad = SPI("127.0.0.1", "test", "wrong", self.server.server_port)
        with self.assertRaises(AuthenticationError):
            bad.list("D:/")
        self.spi.token = "bad"
        with self.assertRaisesRegex(FileError, "Session expired"):
            self.spi.list("D:/")
        self.assertEqual(self.spi.list("C:/"), [])

    def test_size_checks(self):
        (self.base / "D/file").write_bytes(b"abc")
        with self.assertRaisesRegex(FileError, "size mismatch"):
            self.spi.read("D:/file", 2)
        with self.assertRaises(FileError):
            self.spi.read("D:/file", 0)
