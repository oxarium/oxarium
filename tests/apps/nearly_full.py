"""The app of backups.py: it holds as much memory as it is told to, writes to one large file all the time, and has 200,000
files that change when it is told to. It runs in a container with Python and nothing else, as `python -c`, so there is no
dollar sign in it: a compose file would take that for a variable.

    /            a page: what one of the files begins with, and the state as JSON
    /hold/N      holds N MiB from now on
    /write/N     writes every Nth file anew
    /digest      begins to read all files; `digest` of the state says what is in them
"""
import hashlib
import http.server
import json
import os
import random
import threading
import time

FILES, DIRECTORIES, SIZES = 200_000, 2_000, (200, 1_000, 6_000, 35_000)
MIB = 1 << 20
held, state = [], {"began": time.time(), "to_write": FILES, "held_mib": 0, "digest": None}
orders, holding = [], threading.Lock()


def path(n):
    return f"/data/files/{n % DIRECTORIES:04}/{n:06}"


def write(every):
    """With content that cannot be made smaller."""
    dice = random.Random(time.time_ns())
    chosen = range(0, FILES, every)
    state["to_write"] = len(chosen)
    for n in chosen:
        with open(path(n), "wb") as f:
            f.write(dice.randbytes(dice.choice(SIZES)))
        state["to_write"] -= 1


def begin():
    if os.path.exists("/data/filled"):
        state["to_write"] = 0
        return
    for d in range(DIRECTORIES):
        os.makedirs(f"/data/files/{d:04}", exist_ok=True)
    write(1)
    open("/data/filled", "w").close()


def keep_busy():
    dice = random.Random(3)
    with open("/data/busy", "w+b", buffering=0) as f:
        f.truncate(64 * MIB)
        while True:
            f.seek(dice.randrange(64 * MIB // 4096) * 4096)
            f.write(dice.randbytes(4096))
            time.sleep(0.05)


def hold(mib):
    """Every page of it has something in it. Not all at once: an app does not take a gigabyte within a second either.
    The newest order counts: one that has waited at the router for the app's start may still be at work when the next comes."""
    orders.append(mib)
    mine = len(orders)
    with holding:
        if mine < len(orders):
            return
        del held[mib:]
        while len(held) < mib and mine == len(orders):
            held.append(bytearray(os.urandom(4096)) * 256)
            state["held_mib"] = len(held)
            time.sleep(0.005)
        state["held_mib"] = len(held)


def digest():
    state["digest"], of = None, hashlib.sha256()
    for n in range(FILES):
        with open(path(n), "rb") as f:
            of.update(f.read())
    state["digest"] = of.hexdigest()


class Page(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        what, _, n = self.path.strip("/").partition("/")
        work = {"hold": hold, "write": write, "digest": digest}.get(what)
        if work:
            threading.Thread(target=work, args=(int(n),) if n else (), daemon=True).start()
        try:
            with open(path(random.randrange(FILES)), "rb") as f:
                begins = f.read(64).hex()
        except FileNotFoundError:
            begins = None
        body = json.dumps({**state, "file": begins}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


os.makedirs("/data/files", exist_ok=True)
for work in (begin, keep_busy):
    threading.Thread(target=work, daemon=True).start()
http.server.ThreadingHTTPServer(("", 8080), Page).serve_forever()
