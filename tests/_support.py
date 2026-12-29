"""Shared test helpers: load a script with a made-up key, a fixed date and no internet.

Importing this blocks every connection except to this computer. The scripts are given a
temporary folder as their location, so a real .env is never opened."""
import contextlib
import datetime
import http.server
import io
import os
import socket
import sys
import tempfile
import threading
import types
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = ("pl_model", "liga_portugal_model", "cl_corners_model", "regular_prediction_model")
KEYS = ("FOOTBALL_DATA_KEY", "APISPORTS_KEY")
FAKE = "synthetic" + "Q7" * 11              # made up, and built here so no file holds a key-like text
TODAY = (2026, 12, 28)

os.environ["NO_PROXY"] = "*"                # a proxy would carry local requests elsewhere
_connect, _getaddrinfo = socket.socket.connect, socket.getaddrinfo


def _local(host):
    if host not in ("127.0.0.1", "::1", "localhost"):
        raise OSError("tests may not use the internet")


def _guarded_connect(self, address):
    _local(address[0])
    return _connect(self, address)


def _guarded_getaddrinfo(host, *args, **kwargs):
    _local(host)
    return _getaddrinfo(host, *args, **kwargs)


socket.socket.connect, socket.getaddrinfo = _guarded_connect, _guarded_getaddrinfo


class FixedDate(datetime.date):
    @classmethod
    def today(cls):
        return cls(*TODAY)


class FixedDateTime(datetime.datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(*TODAY, 9, tzinfo=tz)


def source(name):
    with open(os.path.join(ROOT, name + ".py"), encoding="utf-8-sig") as f:
        return f.read()


def load(name, key=FAKE):
    """A fresh copy of the script, as if imported on TODAY with this key in the environment. key="": it has read none yet."""
    mod = types.ModuleType(name)
    mod.__file__ = os.path.join(tempfile.gettempdir(), "no-such-folder", "nested", name + ".py")
    with environment(FOOTBALL_DATA_KEY=key), mock.patch("datetime.date", FixedDate), \
            mock.patch("datetime.datetime", FixedDateTime):
        exec(compile(source(name), name + ".py", "exec"), mod.__dict__)
        if key and hasattr(mod, "API_KEY"):      # read at the first request; here at once, while it is set
            mod.API_KEY = mod._load_api_key()
    return mod


@contextlib.contextmanager
def environment(**values):
    """Only these key variables are set; the caller's own are put back afterwards."""
    with mock.patch.dict(os.environ):
        for k in KEYS:
            os.environ.pop(k, None)
        os.environ.update(values)
        yield


@contextlib.contextmanager
def captured():
    """Collects everything written to stdout and stderr."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        yield out


@contextlib.contextmanager
def empty_folder():
    """Work in a temporary folder: with --export-csv, the league scripts write a file where they are run."""
    before = os.getcwd()
    with tempfile.TemporaryDirectory() as d:
        os.chdir(d)
        try:
            yield d
        finally:
            os.chdir(before)


@contextlib.contextmanager
def arguments(*args):
    with mock.patch.object(sys, "argv", list(args)):
        yield


class Server:
    """A local web server. `answer(path, n)` -> (status, headers, body) for the n-th request.
    The status is a code, or a code with a reason of the server's own: (500, "Oops")."""

    def __init__(self, answer):
        self.seen = seen = []               # (path, headers) of every request

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path, dict(self.headers)))
                status, headers, body = answer(self.path, len(seen))
                self.send_response(*(status if isinstance(status, tuple) else (status,)))
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                with contextlib.suppress(OSError):          # the client may have given up
                    self.wfile.write(body)

            def log_message(self, *args):
                pass

        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        self.port = self._httpd.server_port
        self.url = f"http://127.0.0.1:{self.port}"

    def __enter__(self):
        threading.Thread(target=self._httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self._httpd.shutdown()
        self._httpd.server_close()
