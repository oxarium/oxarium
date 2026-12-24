"""Runs in the sandbox. `/` answers and closes the connection, as every HTTP/1.0 server does (the app
closes first). `/out` also opens a connection to the host, sends one byte and closes it first."""
import socket
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = sys.argv[1]


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/out":
            with socket.create_connection((HOST, 9000), timeout=10) as s:
                s.sendall(b"X")
        body = b"x" * 200
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


ThreadingHTTPServer(("0.0.0.0", 8080), Page).serve_forever()
