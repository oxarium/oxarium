"""The first hour's app: `/` says that it runs; `/db` says whether it has a database and reaches it
(`database: none`, `database: 42`, or `database: error ...`), so that the first hour can tell when the
database the console made is one that the app uses. It starts without a database."""

import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import psycopg


def database():
    url = os.environ.get("DATABASE_URL")
    if not url:
        return "database: none"
    try:
        with psycopg.connect(url, autocommit=True, connect_timeout=10) as c:
            return f"database: {c.execute('SELECT 40 + 2').fetchone()[0]}"
    except Exception as error:  # what is wrong is the answer
        return f"database: error {type(error).__name__}"


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        body = (database() if self.path.startswith("/db") else "the first hour's app runs").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Page).serve_forever()
