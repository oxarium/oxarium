"""Serves releases over HTTPS the way GitHub does, for install.sh (gate.sh):

    /releases/latest                       302 -> /releases/tag/v<LATEST>
    /releases/tag/v<version>               200
    /releases/latest/download/<file>       302 -> /releases/download/v<LATEST>/<file>
    /releases/download/v<version>/<file>   ROOT/<version>/<file>

    release_server.py ROOT LATEST CERT KEY PORT

It listens on the runner's loopback, which the machine reaches as 10.0.2.2. Every request is logged.
"""

import http.server
import os
import re
import ssl
import sys

root, latest, cert, key, port = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5])
NAME = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+_-]*$")


class Releases(http.server.BaseHTTPRequestHandler):
    def answer(self, body):
        path = self.path.split("?")[0]
        if path == "/releases/latest":
            return self.redirect(f"/releases/tag/v{latest}")
        m = re.match(r"^/releases/latest/download/([^/]+)$", path)
        if m:
            return self.redirect(f"/releases/download/v{latest}/{m.group(1)}")
        m = re.match(r"^/releases/tag/v([^/]+)$", path)
        if m and NAME.match(m.group(1)) and os.path.isdir(os.path.join(root, m.group(1))):
            return self.send(200, b"release\n", "text/plain", body)
        m = re.match(r"^/releases/download/v([^/]+)/([^/]+)$", path)
        if m and NAME.match(m.group(1)) and NAME.match(m.group(2)):
            file = os.path.join(root, m.group(1), m.group(2))
            if os.path.isfile(file):
                with open(file, "rb") as f:
                    return self.send(200, f.read(), "application/octet-stream", body)
        self.send(404, b"not found\n", "text/plain", body)

    def redirect(self, location):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def send(self, status, data, kind, body):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if body:
            self.wfile.write(data)

    def do_GET(self):
        self.answer(True)

    def do_HEAD(self):
        self.answer(False)


server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Releases)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.minimum_version = ssl.TLSVersion.TLSv1_2
context.load_cert_chain(cert, key)
server.socket = context.wrap_socket(server.socket, server_side=True)
server.serve_forever()
