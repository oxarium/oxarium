"""Opens RATE connections a second to the app in the sandbox for SECONDS, one request each, and says
what the sandbox's own processes hold (anonymous memory) and use (CPU) meanwhile.

  drive.py APP_IP HOST_IP MODE RATE SECONDS AFTER

MODE, what this side does with a connection:
  early     closes it when the answer is complete (what an HTTP client does with `Connection: close`)
  fin       waits for the app's end of the connection, then closes it
  reset     waits for the app's end of the connection, then resets it
  out-fin   as `reset`, and the connections the app opens and closes itself are closed
  out-reset as `reset`, and those are reset
"""
import os
import socket
import struct
import sys
import threading
import time

app, host, mode, rate, seconds, after = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]), int(sys.argv[5]), int(sys.argv[6])
RESET = struct.pack("ii", 1, 0)
TICK = os.sysconf("SC_CLK_TCK")
done = {"ok": 0, "failed": 0}
lock = threading.Lock()


def reset(s):
    s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, RESET)


def visit():
    try:
        with socket.create_connection((app, 8080), timeout=20) as s:
            s.sendall(b"GET %s HTTP/1.1\r\nHost: app\r\n\r\n" % (b"/out" if mode.startswith("out") else b"/"))
            got = b""
            while b"\r\n\r\n" not in got or len(got) < got.index(b"\r\n\r\n") + 204:
                piece = s.recv(4096)
                if not piece:
                    raise OSError("cut short")
                got += piece
            if mode != "early":
                while s.recv(4096):
                    pass
            if mode in ("reset", "out-fin", "out-reset"):
                reset(s)
        with lock:
            done["ok"] += 1
    except OSError as error:
        with lock:
            done["failed"] += 1
            if done["failed"] < 4:
                print("failed:", error, flush=True)


def serve():
    """What the app connects to."""
    listener = socket.create_server((host, 9000), backlog=512)

    def one(s):
        with s:
            while s.recv(16):
                pass
            if mode == "out-reset":
                reset(s)

    while True:
        s, _ = listener.accept()
        threading.Thread(target=one, args=(s,), daemon=True).start()


def sandbox():
    """Anonymous memory in MiB and CPU seconds of the sandbox's processes."""
    anon = ticks = 0
    names = {}
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            line = open(f"/proc/{pid}/cmdline", "rb").read().replace(b"\0", b" ").decode(errors="replace")
            status = open(f"/proc/{pid}/status").read()
            stat = open(f"/proc/{pid}/stat").read()
        except OSError:
            continue
        name = status.split("\n", 1)[0].split("\t")[1]
        if "gvisor" not in name and "runsc" not in name and "runsc-sandbox" not in line:
            continue
        kib = sum(int(x.split()[1]) for x in status.splitlines() if x.startswith("RssAnon:"))
        anon += kib
        names[name] = names.get(name, 0) + kib
        ticks += sum(map(int, stat.rsplit(")", 1)[1].split()[11:13]))
    return anon / 1024, ticks / TICK, names


for _ in range(100):
    try:
        socket.create_connection((app, 8080), timeout=1).close()
        break
    except OSError:
        time.sleep(0.3)
if mode.startswith("out"):  # the host's address exists only once the sandbox's network does
    threading.Thread(target=serve, daemon=True).start()
time.sleep(3)
print(mode, "processes (KiB):", sandbox()[2], flush=True)
start, before = time.monotonic(), sandbox()[1]
n, shown = 0, 0
curve = []
while time.monotonic() - start < seconds + after:
    now = time.monotonic() - start
    if now < seconds:
        while n < now * rate:
            threading.Thread(target=visit, daemon=True).start()
            n += 1
    if now >= shown:
        curve.append((shown, round(sandbox()[0])))
        shown += 10
        if now < seconds:
            busy = sandbox()[1]
    time.sleep(0.005)
print("RESULT", mode, f"{rate}/s for {seconds} s: ok {done['ok']}, failed {done['failed']},",
      f"CPU {1e6 * (busy - before) / max(done['ok'], 1):.0f} us a request,", "anon MiB at second", " ".join(f"{a}:{b}" for a, b in curve), flush=True)
