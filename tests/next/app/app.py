"""Answers every request with the build that it is. The broken one ends 30 s after its start, each time."""
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BROKEN = bool(os.environ.get("BROKEN"))


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"broken" if BROKEN else b"good"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def give_up():
    time.sleep(30)
    print("the queue does not answer: giving up", flush=True)
    os._exit(1)


if BROKEN:
    threading.Thread(target=give_up, daemon=True).start()
ThreadingHTTPServer(("", 8080), Page).serve_forever()
