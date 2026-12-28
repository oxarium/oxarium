#!/usr/bin/env python3
"""Try, in the place of the part `hungry`: what the router's questions on quiet connections do for an app, and what they cost.

    hungry.py STATE.json OUT.jsonl DETAILS.json [...]    does it, in WORKDIR
    hungry.py report DETAILS.json                        what was found, in Markdown

1. A page, a form and a stream are on their way in an app when it is ended as the kernel ends one: when is each of them over?
2. So many streams are open and nothing comes on them: the processor time of the app and of the router in a minute.
3. The app may sleep after a minute without a visitor: when does it, how often was its network asked until then, and does it
   stay asleep?
"""
import base64
import contextlib
import http.client
import json
import os
import re
import sys
import threading
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "one-server")]
import apps  # noqa: E402 - the client of the store
import drive  # noqa: E402 - the gate's own client

IMAGE = "docker.io/library/python:3.14-alpine@sha256:9d944bbbe74e157fd2489f44c5217fdf29c5edde90a11f1a99626570ae0ce193"
ALL, PATIENCE_S, STREAMS = "/sys/fs/cgroup/oxarium", 95, 200
# Each start has a name of its own. A request that names it is taken and never answered.
APP = r'''
import asyncio, secrets

start = secrets.token_hex(4)
HERE = b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\nc\r\ndata: here\n\n\r\n"
PAGE = b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: 8\r\n\r\n" + start.encode()


async def serve(reader, writer):
    try:
        while True:
            head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1").lower().split("\r\n")
            for field in head:
                if field.startswith("content-length:"):
                    await reader.readexactly(int(field.split(":")[1]))
            if head[0].startswith("get /open") or f"?{start} " in head[0]:
                if head[0].startswith("get /open"):
                    writer.write(HERE)
                await reader.read()
                return
            writer.write(PAGE)
            await writer.drain()
    except (asyncio.IncompleteReadError, ConnectionError):
        pass
    finally:
        writer.close()


async def main():
    async with await asyncio.start_server(serve, "0.0.0.0", 8080, backlog=1024) as server:
        await server.serve_forever()


asyncio.run(main())
'''
CONFIG = """[services.web]
kind = "web"
port = 8080
start = "exec python3 -u -c \\"import base64,zlib;exec(zlib.decompress(base64.b64decode('%s')))\\""
health = { path = "/", interval_s = 10, timeout_s = 2, start_timeout_s = 60 }
""" % base64.b64encode(zlib.compress(APP.encode(), 9)).decode()


def on_server(script, timeout=60):
    return drive.on_machine("sh", "-c", script, timeout=timeout)


class Visit:
    """One request on a connection of its own."""

    def __init__(self, url, path, method="GET", body=None):
        self.connection = http.client.HTTPSConnection(url.removeprefix("https://").strip("/"), timeout=PATIENCE_S, context=drive.tls())
        self.connection.request(method, path, body=body, headers={"User-Agent": drive.BROWSER})

    def answer(self):
        """(status, what is there of the page)"""
        self.head = self.connection.getresponse()
        return self.head.status, self.head.read1(200).decode()

    def end(self):
        """How it ended: its status, or what came instead, and when."""
        try:
            said = self.answer()[0]
        except (OSError, http.client.HTTPException) as error:
            said = type(error).__name__
        return said, time.time()

    def stream_ends(self):
        try:
            said = "ended" if not self.head.read1(200) else "said something"
        except (OSError, http.client.HTTPException) as error:
            said = type(error).__name__
        return said, time.time()


def start_of(url, seconds=10):
    """The name of the app's present start, or None while it does not answer."""
    status, said = apps.Page().open(url, timeout=seconds)
    return said if status == 200 and re.fullmatch("[0-9a-f]{8}", said) else None


def router():
    """The process of the HTTP router, and its folder among the cgroups."""
    pid = on_server("pgrep -o oxarium-http-ro")
    return pid, "/sys/fs/cgroup" + on_server(f"cut -d: -f3 /proc/{pid}/cgroup")


def asked():
    """How often the router's kernel has asked about a quiet connection since the router has started."""
    names, numbers = (line.split() for line in on_server(f"nsenter -t {router()[0]} -n grep ^TcpExt /proc/net/netstat").splitlines())
    return int(numbers[names.index("TCPKeepAlive")])


def cpu_ms(folder):
    return int(re.search(r"usage_usec (\d+)", on_server(f"cat {folder}/cpu.stat"))[1]) / 1000


def measure(state_path, out, details_path, *_):
    state, found = json.load(open(state_path)), {}
    apps.names_lead_to_the_edge()
    owner = apps.owner(state)
    project = owner.call("POST", f"/v1/workspaces/{state['workspace']}/projects", {"name": "Quiet"})
    environment = next(e for e in owner.call("GET", f"/v1/projects/{project['id']}/environments")["data"] if e["kind"] == "production")
    place = f"/v1/environments/{environment['id']}"
    images = {"type": "images", "images": {"web": IMAGE}, "config": CONFIG}
    apps.deployed(owner, owner.call("POST", f"{place}/deployments", {"source": images})["id"])
    service = next(s for s in owner.call("GET", f"{place}/services")["data"] if s["service_name"] == "web")["service_id"]
    url = f"https://web-{project['ref']}.apps.{drive.DOMAIN}/"
    drive.wait("its page", lambda: start_of(url), 60, 1)

    def folder():
        ids = apps.platform(f"SELECT id FROM instances WHERE service_id = '{service}'").split()
        return on_server(" ".join(["ls -d", *(f"{ALL}/i-{i}-g*" for i in ids), "2>/dev/null | tail -1"]))

    def ended():
        rounds = found["ended"] = []
        for _ in range(3):
            start = start_of(url)
            stream = Visit(url, "/open")
            stream.answer()
            page, form = Visit(url, f"/?{start}"), Visit(url, f"/?{start}", "POST", "x=1")
            time.sleep(3)
            over, at = {}, time.time()
            on_server(f"echo 1 > {folder()}/cgroup.kill")
            waits = [
                threading.Thread(target=lambda name, end: over.update({name: end()}), args=pair, daemon=True)
                for pair in (("page", page.end), ("form", form.end), ("stream", stream.stream_ends))
            ]
            for wait in waits:
                wait.start()
            drive.wait("the app after its end", lambda: (now := start_of(url, 2)) and now != start, 120, 0.2)
            back = time.time() - at
            for wait in waits:
                wait.join(PATIENCE_S + 5)
            rounds.append({"back_s": round(back, 1)} | {name: [said, round(when - at, 1)] for name, (said, when) in over.items()})
            print(rounds[-1], flush=True)
            time.sleep(75)
        return {"rounds": rounds}

    def silent():
        found["silent"] = rows = []
        streams = []
        for wanted in (0, STREAMS):
            while len(streams) < wanted:
                stream = Visit(url, "/open")
                if stream.answer()[0] != 200:
                    raise RuntimeError(f"stream {len(streams) + 1}: {stream.head.status}")
                streams.append(stream)
            time.sleep(12)
            places = {"app": folder(), "router": router()[1]}
            before, asks, began = {who: cpu_ms(at) for who, at in places.items()}, asked(), time.monotonic()
            time.sleep(60)
            took = time.monotonic() - began
            row = {"streams": wanted} | {f"{who}_cpu_ms_a_minute": round((cpu_ms(at) - before[who]) * 60 / took, 1) for who, at in places.items()}
            rows.append(row | {"asked_a_minute": round((asked() - asks) * 60 / took)})
            print(rows[-1], flush=True)
        for stream in streams:
            stream.connection.close()
        return {"rows": rows}

    def sleeps():
        at = f"{place}/services/{service}"
        owner.call("PATCH", at, {"sleep_after_s": 60})
        time.sleep(20)
        rows = found["sleep"] = []
        for _ in range(3):
            # Three visitors at once, so three connections that stay.
            visits = [Visit(url, "/") for _ in range(3)]
            if [visit.answer()[0] for visit in visits] != [200] * 3:
                raise RuntimeError("no page")
            asks, began = asked(), time.monotonic()
            drive.wait("sleep without visitors", lambda: owner.call("GET", at)["status"] == "sleeping", 180, 1)
            slept, asks = round(time.monotonic() - began), asked() - asks
            for visit in visits:
                visit.connection.close()
            awake = []
            while time.monotonic() - began < slept + 90:
                awake += [] if owner.call("GET", at)["status"] == "sleeping" else [round(time.monotonic() - began)]
                time.sleep(3)
            rows.append({"asleep_after_s": slept, "asked_until_then": asks, "seen_awake_after_s": awake[:5]})
            print(rows[-1], flush=True)
        return {"rows": rows}

    good = [
        apps.step(out, "what is on its way in an app when it is ended", ended),
        apps.step(out, "streams on which nothing comes", silent),
        apps.step(out, "an app without visitors falls asleep", sleeps),
    ]
    with contextlib.suppress(Exception):
        found["router"] = on_server(f"tr '\\0' '\\n' < /proc/{router()[0]}/environ | grep -i version; readlink /proc/{router()[0]}/exe")
    with open(details_path, "w") as f:
        json.dump(found, f, indent=1)
    return all(good)


def report(details_path):
    found = json.load(open(details_path))
    print("```\n" + "\n".join(f"{part}: {json.dumps(row)}" for part in ("ended", "silent", "sleep") for row in found.get(part, [])) + "\n```")


if __name__ == "__main__":
    if sys.argv[1] == "report":
        report(sys.argv[2])
    else:
        sys.exit(0 if measure(*sys.argv[1:]) else 1)
