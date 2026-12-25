"""The measured site: every page view reads the database (a visit counter and the latest notes).

`/` uses one kept connection, as an app does; `/new` opens a new connection for each request, so
the load phase exercises the Postgres router's connection path (it is never published outside).
`/plain` needs no database, so its first visit wakes the app and leaves the database asleep.
`/internet` fetches a page of the internet from inside the sandbox (real.sh: with ufw on).
`/own-api?host=HOST&address=ADDRESS` calls the project's own API as the server side of an app does:
by its public name, which leads back to this machine. The test's names are in no public DNS: the
request brings the machine's address, or none, and then the name has to be in the app's hosts file.
`/say?word=WORD` prints the word: a line of output, for the console's logs (later.py).
`/named` answers with the addresses that the platform gave the app (move.py).
"""
import html
import http.client
import json
import os
import socket
import ssl
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import psycopg

DATABASE_URL = os.environ["DATABASE_URL"]
NAMED = ("OXARIUM_URL", "OXARIUM_SERVICE_URL", "OXARIUM_AUTH_ISSUER")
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


def own_api(asked):
    host = asked["host"][0]
    address = asked.get("address", [host])[0]
    context = ssl.create_default_context()
    context.check_hostname = False  # the certificate is checked from outside (drive.py, real.sh)
    context.verify_mode = ssl.CERT_NONE
    connection = http.client.HTTPSConnection(host, timeout=10)
    connection.sock = context.wrap_socket(socket.create_connection((address, 443), timeout=10), server_hostname=host)
    try:
        connection.request("GET", "/auth/v1/health")
        response = connection.getresponse()
        said = f"own api {response.status} {response.read(300).decode(errors='replace')}"
        if response.status != 200:
            raise RuntimeError(said)
        return said.encode()
    finally:
        connection.close()


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        if url.path == "/say":
            print(urllib.parse.parse_qs(url.query)["word"][0], flush=True)
            self.answer(200, "text/plain", b"said")
            return
        if url.path == "/named":
            self.answer(200, "application/json", json.dumps({name: os.environ.get(name) for name in NAMED}).encode())
            return
        if url.path in ("/internet", "/own-api"):
            try:
                said = internet() if url.path == "/internet" else own_api(urllib.parse.parse_qs(url.query))
                self.answer(200, "text/plain", said)
            except Exception as error:  # noqa: BLE001 - the 503's text, which the tests print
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
