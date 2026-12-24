"""The registry test's app: `/` answers with its build's salt; `/probe?t=host:port,...` tries a TCP
connection to each target from inside the sandbox and answers {target: [address, open | refused |
timeout | no-name]}. `gateway` in a target is the sandbox's default gateway, `db` the database's host and port
from DATABASE_URL."""

import json
import os
import socket
import struct
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def gateway():
    with open("/proc/net/route") as f:
        for line in f.readlines()[1:]:
            fields = line.split()
            if fields[1] == "00000000":
                return socket.inet_ntoa(struct.pack("<L", int(fields[2], 16)))
    return None


def database():
    url = urllib.parse.urlsplit(os.environ.get("DATABASE_URL", ""))
    return f"{url.hostname}:{url.port or 5432}" if url.hostname else None


def probe(target):
    """target -> (target, [the address tried, what happened])"""
    named = target
    target = target.replace("gateway", gateway() or "gateway")
    if target == "db":
        target = database() or "db:5432"
    host, _, port = target.rpartition(":")
    host = host.strip("[]")
    try:
        infos = socket.getaddrinfo(host, int(port), type=socket.SOCK_STREAM)
    except (socket.gaierror, ValueError):
        return named, [target, "no-name"]
    family, kind, proto, _, address = infos[0]
    tried = f"[{address[0]}]:{address[1]}" if family == socket.AF_INET6 else f"{address[0]}:{address[1]}"
    with socket.socket(family, kind, proto) as s:
        s.settimeout(3)
        try:
            s.connect(address)
            return named, [tried, "open"]
        except ConnectionRefusedError:
            return named, [tried, "refused"]
        except TimeoutError:
            return named, [tried, "timeout"]
        except OSError as error:
            return named, [tried, type(error).__name__]


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        if url.path == "/probe":
            targets = urllib.parse.parse_qs(url.query).get("t", [""])[0].split(",")
            with ThreadPoolExecutor(32) as pool:
                body = json.dumps(dict(pool.map(probe, [t for t in targets if t]))).encode()
            kind = "application/json"
        else:
            with open("/salt") as f:
                body = f"registry app {f.read().strip()}\n".encode()
            kind = "text/plain"
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Page).serve_forever()
