"""The recover gate's app. GET / answers, as JSON, the sha256 of its secret variable (never the value),
the number of rows in `notes`, a checksum over all of them and where the platform says that its users sign
in; GET /plain answers without the database; GET /say?word=WORD prints the word, for the console's logs."""

import hashlib
import http.server
import json
import os
import urllib.parse

import psycopg

SECRET = os.environ.get("SECRET_WORD", "")
URL = os.environ["DATABASE_URL"]
CHECK = "SELECT count(*), coalesce(md5(string_agg(id || ':' || body, ',' ORDER BY id)), '') FROM notes"


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - http.server's name
        try:
            if self.path == "/plain":
                body = {"plain": True}
            elif self.path.startswith("/say?"):
                print(urllib.parse.parse_qs(self.path.partition("?")[2])["word"][0], flush=True)
                body = {"said": True}
            else:
                with psycopg.connect(URL, connect_timeout=5) as conn:
                    rows, checksum = conn.execute(CHECK).fetchone()
                body = {
                    "secret_sha256": hashlib.sha256(SECRET.encode()).hexdigest() if SECRET else "",
                    "rows": rows,
                    "checksum": checksum,
                    "sign_in": os.environ.get("OXARIUM_AUTH_ISSUER", ""),
                }
            self.answer(200, json.dumps(body).encode(), "application/json")
        except Exception as error:  # noqa: BLE001 - the reason goes to the caller
            self.answer(503, f"{type(error).__name__}: {error}".encode(), "text/plain")

    def answer(self, status, data, kind):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


http.server.ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler).serve_forever()
