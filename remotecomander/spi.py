"""The SPI Files CGI in AlpineNext 0.5.8. No redirects, proxies or UART fallback."""
import base64
import http.client
import json
import posixpath
import re
from urllib.parse import quote, urlencode

from .storage import Entry, FileError, Storage, next_path


class AuthenticationError(FileError):
    pass


class SPI(Storage):
    remote = True

    def __init__(self, host, user, password, port=8080, timeout=60):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.token = None
        encoded = base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
        self.headers = {"Authorization": "Basic " + encoded, "Connection": "close"}

    def _http(self, path, data=None):
        headers = self.headers.copy()
        if data is not None:
            headers["Content-Type"] = "application/octet-stream"
        connection = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        try:
            connection.request("POST" if data is not None else "GET", path, data, headers)
            response = connection.getresponse()
            if response.status == 401:
                raise AuthenticationError("Dashboard rejected the login")
            if response.status == 403:
                self.token = None
                self.headers.pop("Cookie", None)
                raise FileError("Session expired. Refresh and check the operation before retrying.")
            if response.status != 200:
                raise FileError(f"Dashboard returned HTTP {response.status}")
            return response.headers, response.read()
        except (OSError, http.client.HTTPException) as exc:
            raise FileError(f"Pi connection failed: {exc}") from exc
        finally:
            connection.close()

    def _call(self, action, body=None, **args):
        if not self.token:
            headers, _ = self._http("/cgi-bin/csrf")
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
        headers, payload = self._http("/cgi-bin/spifs?" + query, body)
        if action == "download" and headers.get_content_type() == "application/octet-stream":
            return payload
        try:
            answer = json.loads(payload)
        except (ValueError, UnicodeError) as exc:
            raise FileError(f"Invalid reply from SPIServe ({action})") from exc
        if not isinstance(answer, dict):
            raise FileError(f"Invalid reply from SPIServe ({action})")
        if answer.get("error"):
            raise FileError(f"{action}: {answer['error']}")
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
        data = self._call("download", file=path)
        if len(data) != size:
            raise FileError(f"Download size mismatch: {path}")
        return data

    def write_new(self, path, data, *, replaces=None):
        self.expect(path, None)
        if self._call("upload", data, name=path).get("size") != len(data):
            raise FileError(f"Upload size mismatch: {path}")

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
