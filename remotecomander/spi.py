"""The SPI Files CGI in AlpineNext 0.5.8. No redirects, proxies or UART fallback."""
import base64
from dataclasses import dataclass
from functools import partial
import http.client
import json
import posixpath
import re
from time import monotonic
from urllib.parse import quote, urlencode

from .storage import Entry, FileError, Storage, next_path


class AuthenticationError(FileError):
    pass


@dataclass(frozen=True)
class Activity:
    """One immutable snapshot. The UI never needs the URL, token or body."""
    action: str
    step: str
    started: float
    updated: float
    limit: float
    done: int = 0
    size: int = 0


BLOCK = 32 * 1024


class SPI(Storage):
    remote = True

    def __init__(self, host, user, password, port=8080, timeout=None, run_request=None):
        self.host = host
        self.port = port
        self.timeout = 60 if timeout is None else timeout
        self.file_timeout = 300 if timeout is None else timeout
        self.run_request = run_request
        self.activity = None
        self.token = None
        encoded = base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
        self.headers = {"Authorization": "Basic " + encoded, "Connection": "close"}

    def _http(self, url, action, path="", data=None, expected=0):
        headers = self.headers.copy()
        started = monotonic()
        limit = self.timeout

        def update(step, done=0, size=0):
            self.activity = Activity(action, step, started, monotonic(), limit, done, size)

        def chunks():
            # Keep the CGI's fixed Content-Length. Yielding progress here measures
            # bytes sent to the Pi socket, never bytes written to the Next card.
            view = memoryview(data)
            update("Sending to Pi", 0, len(view))
            for offset in range(0, len(view), BLOCK):
                chunk = view[offset:offset+BLOCK]
                yield chunk
                update("Sending to Pi", offset + len(chunk), len(view))

        if data is not None:
            headers["Content-Type"] = "application/octet-stream"
            headers["Content-Length"] = str(len(data))
        connection = http.client.HTTPConnection(self.host, self.port, timeout=limit)
        try:
            update("Connecting to Pi")
            connection.connect()
            update("Sending request")
            connection.request("POST" if data is not None else "GET", url,
                               chunks() if data is not None else None, headers)
            if action in ("upload", "download"):
                limit = self.file_timeout
                connection.sock.settimeout(limit)
            sent = len(data) if data is not None else 0
            update("Waiting for Pi reply", sent, sent or expected)
            response = connection.getresponse()
            if response.status == 401:
                raise AuthenticationError("Dashboard rejected the login")
            if response.status == 403:
                self.token = None
                self.headers.pop("Cookie", None)
                raise FileError("Session expired. Refresh and check the operation before retrying.")
            if response.status != 200:
                raise FileError(f"{action} {path}\nPi returned HTTP {response.status}")
            binary = (action == "download"
                      and response.headers.get_content_type() == "application/octet-stream")
            payload = bytearray()
            step = "Receiving from Pi" if binary else "Waiting for Pi result"
            update(step, 0 if binary else sent, expected if binary else sent)
            while chunk := response.read1(BLOCK):
                payload.extend(chunk)
                update(step, len(payload) if binary else sent, expected if binary else sent)
            if response.length:
                raise FileError(f"{action} {path}\nIncomplete reply, missing {response.length:,} bytes")
            return response.headers, bytes(payload)
        except (OSError, http.client.HTTPException) as exc:
            state = self.activity
            elapsed = monotonic() - started
            reason = (f"Timed out (socket limit {limit:g}s)" if isinstance(exc, TimeoutError)
                      else str(exc) or type(exc).__name__)
            lines = [f"{action} · {state.step} · {elapsed:.1f}s", reason,
                     f"Pi {self.host}:{self.port}"]
            if path and action not in ("upload", "download"):
                lines.append(path)
            if state.size:
                direction = "sent to Pi" if data is not None else "received from Pi"
                lines.append(f"{state.done:,} / {state.size:,} bytes {direction}")
            if action == "upload" and state.step != "Connecting to Pi":
                lines.append("Card byte count unknown.")
            if state.step == "Connecting to Pi":
                lines.append("Check the Pi address, port and network connection.")
            elif state.step.startswith("Waiting"):
                lines.append("No complete reply. The Pi may still be busy with SPIServe.")
            if action in ("rename", "mkdir", "rmdir", "delete", "status") and state.step != "Connecting to Pi":
                lines.append("Outcome unknown. Check the Next before retrying.")
            if isinstance(exc, TimeoutError):
                lines.append("Use --timeout SECONDS to change the socket limit.")
            raise FileError("\n".join(lines)) from exc
        finally:
            connection.close()

    def _call(self, action, body=None, *, expected=0, **args):
        operation = partial(self._exchange, action, body, expected, args)
        if self.run_request is None:
            return operation()
        self.activity = None
        return self.run_request(self, operation)

    def _exchange(self, action, body, expected, args):
        if not self.token:
            headers, _ = self._http("/cgi-bin/csrf", "login")
            match = re.search(r"(?:^|;\s*)csrf=([A-Fa-f0-9]+)(?:;|$)",
                              headers.get("Set-Cookie", ""))
            if not match:
                raise FileError("No CSRF cookie from AlpineNext")
            self.token = match[1]
            self.headers["Cookie"] = "csrf=" + self.token
        for path in args.values():
            if next_path(path) != path:
                raise FileError(f"Expected an absolute Next path: {path}")
        query = urlencode(dict(action=action, **args, _csrf=self.token), quote_via=quote)
        target = " → ".join(args.values())
        headers, payload = self._http("/cgi-bin/spifs?" + query, action, target, body, expected)
        if action == "download" and headers.get_content_type() == "application/octet-stream":
            return payload
        try:
            answer = json.loads(payload)
        except (ValueError, UnicodeError) as exc:
            raise FileError(f"Invalid reply from SPIServe ({action})") from exc
        if not isinstance(answer, dict):
            raise FileError(f"Invalid reply from SPIServe ({action})")
        if answer.get("error"):
            detail = f"{action}: {answer['error']}\n{target}"
            if action == "upload":
                detail = (f"Pi rejected upload: {answer['error']}\n"
                          f"{len(body):,} bytes sent to Pi. Card byte count unknown.")
            if "code" in answer:
                detail += f"\nError code: {answer['code']}"
            elif action == "rename":
                detail += "\nThe Pi did not return a filesystem error code. Check both names."
            raise FileError(detail)
        if action == "download":
            raise FileError("Expected binary download")
        if action not in ("list", "status") and answer.get("ok") is not True:
            raise FileError(f"Unconfirmed operation: {action}")
        return answer

    def start(self):
        # The 0.5.8 'status' handler can push server code to Next RAM.
        if self._call("status").get("running") is not True:
            raise FileError("Run .spiserv on the Next, then retry")

    def list(self, directory):
        answer = self._call("list", path=directory)
        if "path" in answer and next_path(str(answer["path"])).casefold() != directory.casefold():
            raise FileError(f"Server returned a different directory for {directory}")
        rows = answer.get("entries")
        if not isinstance(rows, list):
            raise FileError("Missing SPI directory entries")
        result = []
        for row in rows:
            if (not isinstance(row, dict) or not isinstance(row.get("name"), str)
                    or not isinstance(row.get("type"), str)):
                raise FileError("Invalid directory row")
            name = row["name"]
            if name in (".", ".."):
                continue
            kind = {"dir": "dir", "file": "file", "D": "dir", "F": "file"}.get(row.get("type"))
            size = row.get("size", 0 if kind == "dir" else None)
            if not kind or type(size) is not int or size < 0:
                raise FileError(f"Invalid entry for {name}")
            result.append(Entry(self.check_name(name), kind, size if kind == "file" else 0))
        return result

    def read(self, path, size):
        # spifs download returns an error for an empty file even when it exists.
        if size == 0:
            self.expect(path, Entry(posixpath.basename(path), "file", 0))
            return b""
        data = self._call("download", file=path, expected=size)
        if len(data) != size:
            raise FileError(f"Download size mismatch: {path}\nReceived {len(data):,} of {size:,} bytes")
        return data

    def write(self, path, data, previous=None, *, replaces=None):
        answer = self._call("upload", data, name=path)
        if answer.get("size") != len(data):
            raise FileError(f"Upload size mismatch: {path}\n"
                            f"Pi reported {answer.get('size')} of {len(data):,} bytes")

    def mkdir(self, path):
        self._call("mkdir", name=path)

    def rename(self, old, new):
        self.expect(new, None)
        self._call("rename", file=old, dest=new)

    def remove(self, path, directory):
        if directory:
            self._call("rmdir", name=path)
        else:
            self._call("delete", file=path)
