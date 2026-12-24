"""The measured site: every page view reads the database (a visit counter and the latest notes).

`/` uses one kept connection, as an app does; `/new` opens a new connection for each request, so
the load phase exercises the Postgres router's connection path (it is never published outside).
`/plain` needs no database, so its first visit wakes the app and leaves the database asleep.
`/internet` fetches a page of the internet from inside the sandbox (real.sh: with ufw on).
"""
import html
import os
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import psycopg

DATABASE_URL = os.environ["DATABASE_URL"]
conn = None


def fresh():
    with psycopg.connect(DATABASE_URL, autocommit=True, connect_timeout=30) as c:
        return c.execute("SELECT count(*) FROM notes").fetchone()[0], []


def query():
    global conn
    last = None
    for _ in range(2):
        try:
            if conn is None or conn.closed:
                conn = psycopg.connect(DATABASE_URL, autocommit=True)
            with conn.cursor() as cur:
                cur.execute("UPDATE visits SET n = n + 1 RETURNING n")
                (n,) = cur.fetchone()
                cur.execute("SELECT body FROM notes ORDER BY id DESC LIMIT 5")
                return n, [r[0] for r in cur.fetchall()]
        except psycopg.OperationalError as error:
            conn, last = None, error
    raise RuntimeError(f"database unreachable: {last}")


def content(path):
    if path == "/plain":
        return 0, []
    return fresh() if path == "/new" else query()


def internet():
    with urllib.request.urlopen("https://deb.debian.org/debian/", timeout=20) as r:
        return f"internet {r.status}".encode()


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/internet":
            try:
                self.answer(200, "text/plain", internet())
            except Exception as error:  # noqa: BLE001 - the 503's text, which real.sh prints
                self.answer(503, "text/plain", " ".join(str(error).split()).encode())
            return
        try:
            n, notes = content(self.path)
        except Exception as error:  # noqa: BLE001 - the 503's text, which the driver prints
            self.answer(503, "text/plain", " ".join(str(error).split()).encode())
            return
        items = "".join(f"<li>{html.escape(b)}</li>" for b in notes)
        body = (
            "<!doctype html><title>Site</title>"
            '<script defer src="/_oxarium/a.js"></script>'
            f"<h1>Visit {n}</h1><ul>{items}</ul>"
        ).encode()
        self.answer(200, "text/html", body)

    def answer(self, status, kind, body):
        self.send_response(status)
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Page).serve_forever()
