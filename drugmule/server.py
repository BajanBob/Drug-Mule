"""DrugMule web server: standard library only, so the same code runs as a
Windows program, inside the Android app and on a Linux server."""
from __future__ import annotations

import json
import os
import socket
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import db, query, updater, verify
from .config import DB_PATH, VERSION


def _log_error(db_path: Path, what: str, exc: BaseException) -> None:
    """Append the full error to drugmule.log next to the database, so a
    failed download on someone's PC can be diagnosed."""
    import datetime as _dt
    import traceback
    try:
        log = Path(db_path).with_name("drugmule.log")
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(f"\n[{_dt.datetime.now().isoformat(timespec='seconds')}] {what} failed\n")
            fh.write("".join(traceback.format_exception(exc)))
    except OSError:
        pass


class App:
    def __init__(self, db_path: Path, edition: str = "full", auto_update: bool = True):
        self.db_path = Path(db_path)
        self.edition = edition
        self.lock = threading.Lock()
        self.conn = None
        self.update_state = {"running": False, "progress": 0, "message": "", "error": False}
        self.reopen()
        # Look after itself: fetch the database on first run, and refresh it
        # when it is more than a week old. Works offline with what it has.
        if auto_update:
            age = updater.age_days(self.db_path) if self.db_path.exists() else None
            if self.conn is None or (age is not None and age > 7):
                self.run_update(auto=True)

    def reopen(self):
        with self.lock:
            if self.conn:
                self.conn.close()
            self.conn = db.connect(self.db_path, readonly=True) if self.db_path.exists() else None

    def swap(self, replace):
        """Close the database while its file is replaced (needed on Windows)."""
        with self.lock:
            if self.conn:
                self.conn.close()
                self.conn = None
            try:
                replace()
            finally:
                self.conn = db.connect(self.db_path, readonly=True) \
                    if self.db_path.exists() else None

    def run_update(self, auto: bool = False):
        st = self.update_state
        if st["running"]:
            return
        st.update(running=True, progress=0, error=False,
                  message="Checking for this week's database…")

        def work():
            try:
                res = updater.update(self.db_path, edition=self.edition, swap=self.swap,
                                     progress=lambda d, t: st.update(
                                         progress=int(100 * d / max(t, 1)),
                                         message=f"Downloading this week's database… "
                                                 f"{d >> 20} of {t >> 20} MB"))
                st["message"] = ("Database updated: built " + res["built_at"][:10]) \
                    if res["updated"] else "Database is up to date."
            except Exception as e:
                _log_error(self.db_path, "update", e)
                st["error"] = True
                have = "DrugMule keeps working with the database it has." if self.conn else \
                    "Check the internet connection and press Update database, or use " \
                    "Load database file."
                st["message"] = f"Update failed ({type(e).__name__}: {str(e)[:90]}). {have}"
            finally:
                st["running"] = False
        threading.Thread(target=work, daemon=True).start()

    def import_upload(self, rfile, length: int) -> dict:
        """Install a database file uploaded from the browser."""
        import tempfile
        if length <= 0:
            raise ValueError("empty file")
        with tempfile.NamedTemporaryFile(delete=False, dir=self.db_path.parent,
                                         suffix=".upload") as fh:
            left = length
            while left > 0:
                chunk = rfile.read(min(1 << 20, left))
                if not chunk:
                    break
                fh.write(chunk)
                left -= len(chunk)
            path = Path(fh.name)
        try:
            return updater.install_file(path, self.db_path, swap=self.swap)
        finally:
            path.unlink(missing_ok=True)


def make_handler(app: App):
    here = Path(__file__).with_name("static") / "index.html"
    page = here.read_bytes() if here.exists() else \
        resources.files("drugmule").joinpath("static/index.html").read_bytes()
    dpath = Path(__file__).with_name("static") / "disclaimer.md"
    disclaimer = dpath.read_bytes() if dpath.exists() else \
        resources.files("drugmule").joinpath("static/disclaimer.md").read_bytes()

    class Handler(BaseHTTPRequestHandler):
        server_version = f"DrugMule/{VERSION}"

        def log_message(self, *args):  # keep the console quiet
            pass

        def _send(self, body: bytes, ctype: str, status=HTTPStatus.OK):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, status=HTTPStatus.OK):
            self._send(json.dumps(obj, default=str).encode(), "application/json", status)

        def _prefs_file(self):
            return app.db_path.with_name("prefs.json")

        def do_POST(self):
            if urlparse(self.path).path == "/api/prefs":
                if self.client_address[0] not in ("127.0.0.1", "::1"):
                    return self._json({"saved": False})  # shared servers: browser keeps it
                try:
                    n = min(int(self.headers.get("Content-Length", 0)), 2048)
                    incoming = json.loads(self.rfile.read(n) or b"{}")
                    f = self._prefs_file()
                    prefs = json.loads(f.read_text()) if f.exists() else {}
                    if "face" in incoming:
                        if incoming["face"] not in ("lagoon", "clinic", "emerald"):
                            return self._json({"error": "unknown faceplate"},
                                              HTTPStatus.BAD_REQUEST)
                        prefs["face"] = incoming["face"]
                    if "terms" in incoming:  # version of the disclaimer the user accepted
                        import re as _re
                        if not _re.fullmatch(r"\d{1,3}\.\d{1,3}", str(incoming["terms"])):
                            return self._json({"error": "bad terms version"},
                                              HTTPStatus.BAD_REQUEST)
                        prefs["terms"] = str(incoming["terms"])
                    f.parent.mkdir(parents=True, exist_ok=True)
                    f.write_text(json.dumps(prefs))
                    return self._json({"saved": True, **prefs})
                except (ValueError, OSError) as e:
                    return self._json({"error": type(e).__name__}, HTTPStatus.BAD_REQUEST)
            local = self.client_address[0] in ("127.0.0.1", "::1") or \
                getattr(self.server, "allow_remote_update", False)
            if urlparse(self.path).path == "/api/update":
                if not local:
                    return self._json({"error": "updates can only be started on this device"},
                                      HTTPStatus.FORBIDDEN)
                app.run_update()
                return self._json(app.update_state)
            if urlparse(self.path).path == "/api/import":
                if not local:
                    return self._json({"error": "a database can only be loaded on this device"},
                                      HTTPStatus.FORBIDDEN)
                if app.update_state["running"]:
                    return self._json({"error": "an update is already running"},
                                      HTTPStatus.CONFLICT)
                app.db_path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    res = app.import_upload(self.rfile, int(self.headers.get("Content-Length", 0)))
                    app.update_state.update(message="Database loaded: built " + res["built_at"][:10],
                                            error=False)
                    return self._json(res)
                except (ValueError, OSError, EOFError) as e:
                    return self._json({"error": str(e) or type(e).__name__},
                                      HTTPStatus.BAD_REQUEST)
            self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

        def do_GET(self):
            url = urlparse(self.path)
            q = {k: v for k, v in parse_qs(url.query).items()}
            one = lambda k, d="": (q.get(k) or [d])[0]  # noqa: E731
            if url.path in ("/", "/index.html"):
                return self._send(page, "text/html; charset=utf-8")
            if url.path == "/api/update":
                return self._json(app.update_state)
            if url.path == "/disclaimer.md":
                return self._send(disclaimer, "text/markdown; charset=utf-8")
            if url.path == "/api/prefs":
                f = self._prefs_file()
                try:
                    return self._json(json.loads(f.read_text()) if f.exists() else {})
                except (ValueError, OSError):
                    return self._json({})
            if url.path == "/api/live":
                return self._json(verify.live_label_check(one("set_id"), one("quote")))
            conn = app.conn
            if conn is None:
                return self._json({"db": False, "version": VERSION,
                                   "message": "No database yet. Press Update to download "
                                              "this week's build."})
            with app.lock:
                try:
                    if url.path == "/api/meta":
                        return self._json({"db": True, "version": VERSION,
                                           "meta": query.meta(conn),
                                           "sources": query.sources_status(conn),
                                           "warnings": verify.source_warnings(conn)})
                    if url.path == "/api/suggest":
                        return self._json(query.suggest(conn, one("q")))
                    if url.path == "/api/check":
                        drugs = q.get("d", []) or one("drugs").split(",")
                        return self._json(verify.check(conn, drugs[:12]))
                    if url.path == "/api/drug":
                        r = query.resolve(conn, one("name"))
                        if not r["known"]:
                            return self._json({"resolved": r})
                        return self._json({"resolved": r,
                                           **query.drug_profile(conn, r["name"])})
                    if url.path == "/api/search":
                        return self._json(query.fulltext(conn, one("q")))
                except Exception as e:
                    return self._json({"error": f"{type(e).__name__}: {e}"},
                                      HTTPStatus.INTERNAL_SERVER_ERROR)
            self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    return Handler


class Server(ThreadingHTTPServer):
    """On Windows, SO_REUSEADDR lets a second program bind a port that is
    already in use, so a new DrugMule could start "on" 8765 while an old copy
    kept answering the browser. Use exclusive binding there instead."""
    daemon_threads = True
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def bind(host: str, port: int, handler, tries: int = 20) -> Server:
    """Bind `port`, or the next free one if another program holds it."""
    last = None
    for p in ([port + i for i in range(tries)] if port else [0]):
        try:
            return Server((host, p), handler)
        except OSError as e:
            last = e
    raise last


def serve(db_path: Path = DB_PATH, host: str = "127.0.0.1", port: int = 8765,
          open_browser: bool = False, edition: str = "full", allow_remote_update=False):
    app = App(db_path, edition)
    httpd = bind(host, port, make_handler(app))
    if httpd.server_port != port:
        print(f"Port {port} is in use (is another DrugMule already open?); "
              f"using port {httpd.server_port} instead.")
    httpd.allow_remote_update = allow_remote_update
    url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '::') else host}:{httpd.server_port}/"
    print(f"DrugMule {VERSION} running at {url}  (Ctrl+C to stop)")
    if app.conn is None:
        print("No database found yet. Use the Update button or run: drugmule update")
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return httpd


def start_background(db_path: Path, port: int = 0, edition: str = "lite"):
    """Used by the Android app: start on a free port and return the URL."""
    app = App(db_path, edition)
    httpd = bind("127.0.0.1", port, make_handler(app))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{httpd.server_port}/", app
