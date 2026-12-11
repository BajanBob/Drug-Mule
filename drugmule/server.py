"""DrugMule web server: standard library only, so the same code runs as a
Windows program, inside the Android app and on a Linux server."""
from __future__ import annotations

import json
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import db, query, updater, verify
from .config import DB_PATH, VERSION


class App:
    def __init__(self, db_path: Path, edition: str = "full"):
        self.db_path = Path(db_path)
        self.edition = edition
        self.lock = threading.Lock()
        self.conn = None
        self.update_state = {"running": False, "progress": 0, "message": ""}
        self.reopen()

    def reopen(self):
        with self.lock:
            if self.conn:
                self.conn.close()
            self.conn = db.connect(self.db_path, readonly=True) if self.db_path.exists() else None

    def run_update(self):
        st = self.update_state
        if st["running"]:
            return
        st.update(running=True, progress=0, message="Checking for a new database…")

        def work():
            try:
                res = updater.update(self.db_path, edition=self.edition,
                                     progress=lambda d, t: st.update(
                                         progress=int(100 * d / max(t, 1)),
                                         message=f"Downloading… {d >> 20} of {t >> 20} MB"))
                self.reopen()
                st["message"] = ("Updated to the build of " + res["built_at"]) if res["updated"] \
                    else "Already up to date."
            except Exception as e:
                st["message"] = f"Update failed ({type(e).__name__}). DrugMule keeps working " \
                                f"with the database it already has."
            finally:
                st["running"] = False
        threading.Thread(target=work, daemon=True).start()


def make_handler(app: App):
    here = Path(__file__).with_name("static") / "index.html"
    page = here.read_bytes() if here.exists() else \
        resources.files("drugmule").joinpath("static/index.html").read_bytes()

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
                    face = incoming.get("face")
                    if face not in ("lagoon", "clinic", "emerald"):
                        return self._json({"error": "unknown faceplate"}, HTTPStatus.BAD_REQUEST)
                    f = self._prefs_file()
                    prefs = json.loads(f.read_text()) if f.exists() else {}
                    prefs["face"] = face
                    f.parent.mkdir(parents=True, exist_ok=True)
                    f.write_text(json.dumps(prefs))
                    return self._json({"saved": True, **prefs})
                except (ValueError, OSError) as e:
                    return self._json({"error": type(e).__name__}, HTTPStatus.BAD_REQUEST)
            if urlparse(self.path).path == "/api/update":
                if self.client_address[0] not in ("127.0.0.1", "::1") and \
                        not getattr(self.server, "allow_remote_update", False):
                    return self._json({"error": "updates can only be started on this device"},
                                      HTTPStatus.FORBIDDEN)
                app.run_update()
                return self._json(app.update_state)
            self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

        def do_GET(self):
            url = urlparse(self.path)
            q = {k: v for k, v in parse_qs(url.query).items()}
            one = lambda k, d="": (q.get(k) or [d])[0]  # noqa: E731
            if url.path in ("/", "/index.html"):
                return self._send(page, "text/html; charset=utf-8")
            if url.path == "/api/update":
                return self._json(app.update_state)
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


def serve(db_path: Path = DB_PATH, host: str = "127.0.0.1", port: int = 8765,
          open_browser: bool = False, edition: str = "full", allow_remote_update=False):
    app = App(db_path, edition)
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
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
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{httpd.server_port}/", app
