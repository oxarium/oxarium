"""The measured site: every page view reads the database (a visit counter and the latest notes).

`/` uses one kept connection, as an app does; `/new` opens a new connection for each request, so
the load phase exercises the Postgres router's connection path (it is never published outside).
`/plain` needs no database, so its first visit wakes the app and leaves the database asleep.
"""
import html
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import psycopg

DATABASE_URL = os.environ["DATABASE_URL"]
conn = None


def fresh():
    with psycopg.connect(DATABASE_URL, autocommit=True, connect_timeout=30) as c:
        return c.execute("SELECT count(*) FROM notes").fetchone()[0], []


def query():
    global conn
    for _ in range(2):
        try:
            if conn is None or conn.closed:
                conn = psycopg.connect(DATABASE_URL, autocommit=True)
            with conn.cursor() as cur:
                cur.execute("UPDATE visits SET n = n + 1 RETURNING n")
                (n,) = cur.fetchone()
                cur.execute("SELECT body FROM notes ORDER BY id DESC LIMIT 5")
                return n, [r[0] for r in cur.fetchall()]
        except psycopg.OperationalError:
            conn = None
    raise RuntimeError("database unreachable")


def content(path):
    if path == "/plain":
        return 0, []
    return fresh() if path == "/new" else query()


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        try:
            n, notes = content(self.path)
        except Exception as error:  # noqa: BLE001 - shown as a 503 page
            self.send_error(503, str(error))
            return
        items = "".join(f"<li>{html.escape(b)}</li>" for b in notes)
        body = (
            "<!doctype html><title>Site</title>"
            '<script defer src="/_oxarium/a.js"></script>'
            f"<h1>Visit {n}</h1><ul>{items}</ul>"
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Page).serve_forever()
