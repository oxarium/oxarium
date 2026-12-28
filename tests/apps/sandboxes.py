#!/usr/bin/env python3
"""Sandboxes on the installed server, as those have them who run code that nobody has read: the project's own code with the SDK
(sandbox-app/), a person with `oxa`, and an agent with its tools. The part `sandboxes` of apps.sh (README.md beside this file).

    sandboxes.py run STATE.json OUT.jsonl      the project's switch, the guide's examples, what a sandbox cannot reach, everything
                                               that ends one, a preview, `oxa`, an agent, restarts of the server's services
    sandboxes.py after STATE.json OUT.jsonl    after a restart of the machine: none is started again, the next one runs. Then the
                                               project is deleted, and nothing of any of them is left

env: as apps.py, and CLIENT_IMAGE, the project's own code as the machine loads it, and OXA, the program. Tokens and the words that
no log may have are made here and never printed.
"""
import base64
import concurrent.futures
import json
import os
import re
import secrets
import statistics
import subprocess
import sys
import threading
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "one-server"), os.path.join(HERE, "..", "next")]
import addons  # noqa: E402 - a project with code of its own
import apps  # noqa: E402 - the client of the store
import drive  # noqa: E402 - the gate's own client
import from_git  # noqa: E402 - the names of this server in a DNS

APP_MIB = 1024  # the project's code has a file of 100 MB in its memory, more than once
SMALL_MB = 128  # the least that a sandbox may have
KEEPS_MIB = 48  # what the console may take more while such a file goes through it
KEY, ADDRESS = "OXARIUM_SECRET_KEY", "OXARIUM_API_URL"
# None of them may stand in a log, or open in the control plane's database.
WORDS = {what: f"{what}-{secrets.token_hex(16)}" for what in ("env", "stdin", "file")}
CSV = "day,cups\nMonday,12\nTuesday,30\n"
# What an agent might have written: a table goes in, an answer and a picture come out.
SCRIPT = """
import csv, json, os, struct, sys, zlib
rows = list(csv.DictReader(open("data.csv")))
total = sum(int(row["cups"]) for row in rows)
def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
lines = b"".join(b"\\0" + bytes([200, 120, 40]) * 8 for _ in range(8))
os.makedirs("out", exist_ok=True)
with open("out/chart.png", "wb") as f:
    head = struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0)
    f.write(b"\\x89PNG\\r\\n\\x1a\\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(lines)) + chunk(b"IEND", b""))
with open("out/answer.json", "w") as f:
    json.dump({"total": total}, f)
print(f"{total} cups in {len(rows)} days")
print("nothing is missing", file=sys.stderr)
"""
ANSWER = "42 cups in 2 days\n"
# Two development servers as an agent starts them, in the versions that this has been tried with.
INSTALLS = ["npm", "install", "--no-audit", "--no-fund"]
VITE = {
    "package.json": json.dumps({"private": True, "type": "module", "devDependencies": {"vite": "8.4.6"}}),
    "index.html": '<!doctype html>\n<title>Shop</title>\n<body><script type="module" src="/main.js"></script></body>\n',
    "main.js": "document.body.append('first');\n",
}
NEXT_PAGE = """
import { existsSync, readFileSync, writeFileSync } from 'node:fs';

async function say(form) {
  'use server';
  writeFileSync('said.txt', form.get('word'));
}

export default function Page() {
  return (
    <form action={say}>
      <h1>first</h1>
      <p>{existsSync('said.txt') ? readFileSync('said.txt', 'utf8') : 'nothing'}</p>
      <input name="word" />
      <button>Say</button>
    </form>
  );
}
"""
NEXT = {
    "package.json": json.dumps({"private": True, "dependencies": {"next": "16.5.3", "react": "19.3.1", "react-dom": "19.3.1"}}),
    "app/layout.js": "export default function Layout({ children }) {\n  return <html><body>{children}</body></html>;\n}\n",
    "app/page.js": NEXT_PAGE,
}
NEXT_MB = 800  # what its development server needs, with what it installs
# Which of these addresses takes a connection, asked from inside. Many at a time, and fewer than a sandbox may open at once.
REACHES = """
import concurrent.futures, json, socket, sys, time
def opens(target):
    host, _, port = target.rpartition(":")
    try:
        socket.create_connection((host, int(port)), 3).close()
        return True
    except OSError:
        return False
targets, began = json.load(sys.stdin), time.monotonic()
with concurrent.futures.ThreadPoolExecutor(48) as pool:
    found = [target for target, there in zip(targets, pool.map(opens, targets)) if there]
print(json.dumps({"open": found, "seconds": round(time.monotonic() - began, 1)}))
"""
# Where something listens on the machine, and every address that it has or has spoken to in its own networks: the containers too.
PLACES = r"""
ports=$(ss -Hltn | awk '{sub(/.*:/, "", $4); print $4}' | sort -un)
for address in $( { ip -4 -o addr show | awk '{sub(/\/.*/, "", $4); print $4}'; ip -4 neigh show | awk '{print $1}'; } | grep -v '^127\\.' | sort -u); do
  for port in $ports 80 443 5000 5432 6432 8080; do echo "$address:$port"; done
done | sort -u
"""
MEMORY = 'grep ^RssAnon "/proc/$(systemctl show -p MainPID --value "$1")/status"'


class Said(RuntimeError):
    """What the SDK has said to the project's code."""

    def __init__(self, what, error):
        fields = " ".join(f"{e['field']}: {e['code']}" for e in error.get("errors") or [])
        super().__init__(f"the project's code, {what}: {error.get('code') or error.get('name')} {error.get('message')} {fields}".strip())
        self.code, self.errors = error.get("code"), error.get("errors") or []


class Agent(addons.Shop):
    """A project whose code runs what its agent has written, as its owner has it."""

    def asks(self, what, **body):
        """What came of something that its code has done with the SDK."""
        url = f"{self.services()[0]['url'].rstrip('/')}/{what}"
        status, said = apps.Page().open(url, json.dumps(body).encode(), 900, Content_Type="application/json")
        if status != 200:
            raise RuntimeError(f"the project's code, {what}: {status} {said[:300]}")
        said = json.loads(said)
        if "ok" not in said:
            raise Said(what, said["error"])
        self.waited += said["waits"]
        return said["ok"]

    waited = 0  # how often there was no room at first

    def has(self):
        return addons.ask_code(self.url(), "/")

    def allows(self, who):
        """Its switch, which only an admin has."""
        path = f"/v1/projects/{self.project['id']}/deploy-settings"
        return apps.confirmed(self.me, lambda: self.me.call("PATCH", path, {"sandboxes": who}))["sandboxes"]

    def runs_for(self, person, **body):
        """The one call, at the console. A person comes again too when there is no room."""
        began = time.monotonic()
        while True:
            try:
                return person.call("POST", f"/v1/environments/{self.environment}/sandboxes/run", body)
            except drive.Refused as refused:
                if refused.status != 409 or "no_room" not in f"{refused}" or time.monotonic() - began > 60:
                    raise
                time.sleep(refused.again or 1)

    def all_of_them(self):
        """Every one that this environment has had."""
        path, found, more = f"/v1/environments/{self.environment}/sandboxes?limit=100", [], ""
        while True:
            page = self.me.call("GET", path + more)
            found += page["data"]
            if not page["next_cursor"]:
                return found
            more = f"&cursor={urllib.parse.quote(page['next_cursor'], safe='')}"


def is_so(what, there, expected):
    if there != expected:
        raise RuntimeError(f"{what}: {json.dumps(there)[:400]}, and not {json.dumps(expected)[:200]}")


def refused(what, fn, *codes):
    """It has to be refused, with this word or one of these."""
    try:
        fn()
    except Said as said:
        if said.code not in codes:
            raise RuntimeError(f"{what}: {said}, and not {' or '.join(codes)}") from None
        return said
    raise RuntimeError(f"{what}: it was not refused")


def quietly(ask):
    """What it says, or None while nobody answers."""
    try:
        return ask()
    except (RuntimeError, OSError, ValueError):
        return None


def timed(fn):
    began = time.monotonic()
    done = fn()
    return done, round(time.monotonic() - began, 1)


def of(unit):
    """What a service of the server holds of its own (MiB)."""
    return int(drive.on_machine("sh", "-c", MEMORY, "sh", unit).split()[1]) / 1024


def most_of(unit, fn):
    """What it does, and what the service holds: before, and the most meanwhile."""
    over, seen = threading.Event(), [of(unit)]

    def look():
        while not over.wait(0.3):
            seen.append(of(unit))

    watcher = threading.Thread(target=look)
    watcher.start()
    try:
        done = fn()
    finally:
        over.set()
        watcher.join()
    return done, [round(seen[0], 1), round(max(seen), 1)]


# ---------------------------------------------------------------- `oxa`, and an agent with its tools


def called(state, *words):
    known = {"PATH": os.environ["PATH"], "HOME": os.path.abspath("laptop-home"), "OXA_TOKEN": state["token"], "OXA_API_URL": drive.CONSOLE,
             "OXA_CA_FILE": os.environ["CA"], "NO_COLOR": "1"}
    return [os.environ["OXA"], *words], known


def oxa(state, *words, code=0, stdin=None):
    """What `oxa` prints, once it has ended as it should."""
    line, known = called(state, "--project", state["project"]["id"], "--env", "production", *words)
    how = {"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}
    done = subprocess.run(line, capture_output=True, text=True, timeout=900, env=known, **how)
    if done.returncode != code:
        raise RuntimeError(f"oxa {' '.join(words)[:120]}: exit {done.returncode} and not {code}: {done.stdout[-200:]!r} {done.stderr[-400:]!r}")
    return done.stdout


class Tools:
    """An agent that has started `oxa mcp`: one message a line."""

    def __init__(self, state):
        line, known = called(state, "mcp")
        self.process = subprocess.Popen(line, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=known, text=True)
        self.n = 0
        self.ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "gate", "version": "1"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def send(self, message):
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()

    def ask(self, method, params):
        self.n += 1
        self.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        for line in self.process.stdout:
            said = json.loads(line)
            if said.get("id") == self.n:
                if "error" in said:
                    raise RuntimeError(f"{method}: {said['error']}")
                return said["result"]
        raise RuntimeError(f"{method}: oxa mcp has ended")

    def call(self, tool, **arguments):
        """What it answers, and the pictures beside it."""
        said = self.ask("tools/call", {"name": tool, "arguments": arguments})
        if said.get("isError"):  # a sentence, and no JSON
            raise RuntimeError(f"{tool}: {json.dumps(said['content'])[:400]}")
        value = said.get("structuredContent") or json.loads(said["content"][0]["text"])
        return value, [one for one in said["content"] if one["type"] == "image"]

    def close(self):
        self.process.stdin.close()
        self.process.wait(timeout=20)


# ---------------------------------------------------------------- before the restart of the machine


def run(state_path, out_path):
    state = json.load(open(state_path))
    me = apps.owner(state)
    kept = {}

    def step(what, fn):
        return apps.step(out_path, what, fn)

    def begin():
        project = me.call("POST", f"/v1/workspaces/{state['workspace']}/projects", {"name": "Agent"})
        state["project"] = {"id": project["id"], "name": project["name"], "ref": project["ref"]}
        kept["shop"] = shop = Agent(me, project)
        # The names of a server lead to it from the outside. Its containers ask a DNS, and `oxa` asks the runner.
        from_git.names_lead_here(urllib.parse.urlsplit(drive.CONSOLE).hostname, f"{project['ref']}.apps.{drive.DOMAIN}")
        asks = f"echo OXARIUM_NODE_INSTANCE_DNS={from_git.FORGES_NAME_SERVER} >> /etc/oxarium/node.env && systemctl restart oxarium-node"
        drive.on_machine("sh", "-c", asks)
        shop.deploy()
        if {KEY, ADDRESS} & set(shop.has()["has"]):
            raise RuntimeError("it has a key before anybody has switched something on")
        is_so("the switch of a new project", me.call("GET", f"/v1/projects/{project['id']}/deploy-settings")["sandboxes"], "people")
        state["token"] = me.call("POST", f"/v1/workspaces/{state['workspace']}/tokens", {
            "name": "sandboxes", "scopes": ["projects:read", "sandboxes:run"], "project_id": project["id"], "expires_in_days": 1,
        })["token"]

    if not step("a project whose code has no key, and a token for sandboxes", begin):
        return
    shop = kept["shop"]

    def by_a_person():
        """The first one loads its image. The next ones are there at once."""
        first, first_s = timed(lambda: shop.runs_for(me, command=["python", "-c", "print(6 * 7)"]))
        is_so("the first call", [first["exit_code"], first["problem"], first["detail"], first["stdout"]], [0, None, None, "42\n"])
        next_s = [timed(lambda: is_so("one of the next", shop.runs_for(me, command=["echo", "here"])["stdout"], "here\n"))[1] for _ in range(5)]
        knows = shop.runs_for(me, command=["env"])["stdout"]
        ours = [line.split("=")[0] for line in knows.splitlines() if re.match(r"(OXARIUM|DATABASE|PG|S3|CACHE)", line)]
        if ours or state["project"]["ref"] in knows:
            raise RuntimeError(f"a sandbox knows something of its project: {ours or 'its address'}")
        one = shop.all_of_them()[0]
        is_so("the newest in the list", [one["state"], one["end"], one["created_by"]["type"]], ["ended", "ended", "account"])
        return {"with_its_image_s": first_s, "then_s": statistics.median(next_s)}

    step("somebody runs a command in a sandbox, which knows nothing of the project", by_a_person)

    def switched_on():
        """The key of the project's code counts from then on, and only as long as it is switched on."""
        is_so("the switch", shop.allows("people_and_app"), "people_and_app")
        service = shop.services()[0]
        if not service["config_stale"]:
            raise RuntimeError("nobody says that the project's code has to start again for its new variables")
        shop.restart()
        if not {KEY, ADDRESS} <= set((has := shop.has())["has"]):
            raise RuntimeError(f"after its start it has {has['has']}")
        first = shop.asks("run", command=["echo", "from the code"])
        is_so("its first call", [first["exitCode"], first["stdout"]], [0, "from the code\n"])
        shop.allows("people")
        off = refused("a call once it is switched off", lambda: shop.asks("run", command=["true"]), "forbidden", "http_404")
        shop.allows("people_and_app")
        again = lambda: shop.asks("run", command=["true"])["exitCode"] == 0  # noqa: E731
        drive.wait("a call once it is switched on again", lambda: quietly(again), 30, 1)
        return {"seconds": first["seconds"], "switched_off": off.code}

    if not step("the project's own code may do it once an admin has said so", switched_on):
        return

    def guide():
        """The first three examples of the SDK's page."""
        files = {"main.py": SCRIPT, "data.csv": CSV}
        one = shop.asks("run", files=files, command=["python", "main.py"], collect=["out/*"], timeoutS=30)
        is_so("files in, a command, files out", [one["exitCode"], one["stdout"], one["stderr"]], [0, ANSWER, "nothing is missing\n"])
        answer, chart = one["files"]
        is_so("the answer", [answer["path"], json.loads(answer["text"])], ["out/answer.json", {"total": 42}])
        is_so("the picture", [chart["path"], chart["text"], chart["came"]], ["out/chart.png", None, chart["bytes"]])
        is_so("bytes that are no text", shop.asks("bytes", size=300_000), {"exitCode": 0, "same": True})
        code = 'import pandas\nprint(pandas.read_csv("data.csv")["cups"].sum())\n'
        installs = ["sh", "-c", "pip install -q pandas && python main.py"]
        more = shop.asks("run", files={"main.py": code, "data.csv": CSV}, command=installs, internet=True, timeoutS=300)
        is_so("something that it installs first", [more["exitCode"], more["problem"], more["stdout"]], [0, None, "42\n"])
        other = shop.asks("run", image="python:3.14-slim", command=["python", "--version"])
        if not other["stdout"].startswith("Python 3.14"):
            raise RuntimeError(f"another image: {json.dumps(other)[:300]}")
        return {"first_s": one["seconds"], "installs_s": more["seconds"], "another_image_s": other["seconds"]}

    step("the guide's examples: files in and out, a picture, something that is installed first, another image", guide)

    def page():
        """The guide's fourth: one that stays over several requests."""
        words = [f"<h1>{secrets.token_hex(4)}</h1>", f"<h1>{secrets.token_hex(4)} again</h1>"]
        said = shop.asks("page", user="42", words=words, port=5173)
        is_so("what it serves", said["pages"], words)
        is_so("its file", [said["read"], said["nothing"], said["folder"]], [words[1], None, [["index.html", "file", len(words[1])]]])
        is_so("found by its label", said["found"], [said["id"]])
        is_so("its server", [said["started"], said["server"]["state"], '"GET / HTTP/1.1" 200' in said["server"]["printed"]], ["running", "running", True])
        is_so("what was removed", said["removed"], None)
        is_so("its end", [said["end"], said["after"]], ["ended", "sandbox_ended"])
        if not 895 <= said["longer_s"] <= 1000:
            raise RuntimeError(f"1,800 s from then on in place of 900 from its start gave it {said['longer_s']} s more")
        return {"created_s": said["created_s"]}

    step("a page that an agent has built, over several requests", page)

    def address():
        """A link to it, for whoever gets that and for nobody else."""
        words = f"<h1>{secrets.token_hex(4)}</h1>"
        its = shop.asks("address", files={"index.html": words}, command=["python", "-m", "http.server", "5173"], port=5173)
        at, WORDS["key"] = its["url"].split("/?key=")
        person, stranger = apps.Page(), lambda url, **headers: apps.Page().open(url, **headers)
        nobody = stranger(f"https://sbx-{'0' * 16}.apps.{drive.DOMAIN}/")
        try:
            is_so("a name that nobody has", nobody[0], 404)
            drive.wait("the page behind its link", lambda: person.open(its["url"]) == (200, words), 20, 0.2)
            is_so("the next page, without the key", person.open(f"{at}/index.html"), (200, words))
            is_so("a program that says the key", stranger(f"{at}/", x_oxarium_sandbox_key=WORDS["key"]), (200, words))
            is_so("whoever has its name only", stranger(f"{at}/"), nobody)
            is_so("whoever has another key", stranger(f"{at}/?key={secrets.token_urlsafe(32)}"), nobody)
            opens = lambda port: me.call("POST", f"/v1/sandboxes/{its['id']}/ports", {"port": port})["url"]  # noqa: E731
            is_so("the same port again", opens(5173), its["url"])
            status, said = person.open(opens(5174))
            is_so("a port where nothing listens", [status, "listen on 0.0.0.0" in said], [502, True])
        finally:
            shop.asks("ends", id=its["id"])
        return {"gone_s": timed(lambda: drive.wait("nobody is led there any more", lambda: stranger(its["url"]) == nobody, 30, 0.1))[1]}

    step("an address for a port: whoever has the link sees the page, and nobody else that there is one", address)

    def words_for_all():
        """How a command can end, in the words of the SDK."""
        given = {"env": {"WORD": WORDS["env"]}, "stdin": WORDS["stdin"], "files": {"note": WORDS["file"]}, "folder": "/tmp/elsewhere"}
        one = shop.asks("run", command=["sh", "-c", 'cat - note; echo "$WORD"; pwd; exit 3'], **given)
        printed = f"{WORDS['stdin']}{WORDS['file']}{WORDS['env']}\n/tmp/elsewhere\n"
        is_so("what it was given", [one["exitCode"], one["problem"], one["stdout"] == printed], [3, None, True])
        late = shop.asks("run", command=["sh", "-c", "echo begun; sleep 30"], timeoutS=2)
        is_so("too slow", [late["exitCode"], late["problem"], late["stdout"]], [None, "timed_out", "begun\n"])
        hungry = shop.asks("run", command=["python", "-c", "x = b'x' * (1 << 30)"], memoryMb=SMALL_MB)
        is_so("too much memory", [hungry["exitCode"], hungry["problem"]], [None, "out_of_memory"])
        full = shop.asks("run", command=["sh", "-c", "head -c 400000000 /dev/zero > full || echo told"], diskMb=256)
        is_so("too much on its disk", [full["exitCode"], full["diskFull"], full["stdout"]], [0, True, "told\n"])
        nothing = shop.asks("run", command=["no-such-program"])
        is_so("no such program", [nothing["exitCode"], nothing["problem"]], [None, "not_found"])
        wrong = refused("no such image", lambda: shop.asks("run", image="oxarium-has-no-such/image", command=["true"]), "validation_failed")
        is_so("where it is wrong", [e["field"] for e in wrong.errors], ["image"])
        large = refused("more than all of them may have", lambda: shop.asks("run", memoryMb=8192, command=["true"]), "validation_failed")
        is_so("why it is too large", [(e["field"], e["code"]) for e in large.errors], [("memory_mb", "does_not_fit")])
        state["ceiling_mb"] = large.errors[0]["limit"]
        return {"all_may_have_mb": state["ceiling_mb"]}

    step("the project's code is told how a command has ended, and what was wrong", words_for_all)

    def developed(what, visit, **serves):
        """Somebody has the page of a development server open, from the outside, while the agent goes on with it."""
        its = shop.asks("address", installs=INSTALLS, internet=True, **serves)
        try:
            host = urllib.parse.urlsplit(its["url"]).hostname
            from_git.names_lead_here(host)
            # The name server reads that list every two seconds at most. Until then this is a name that nobody has.
            knows = lambda: subprocess.run(["resolvectl", "query", "--cache=no", host], capture_output=True).returncode == 0  # noqa: E731
            known_s = timed(lambda: drive.wait(f"the runner's name server knows {host}", knows, 20, 0.2))[1]
            said = shop.asks("watched", **{"with": what}, id=its["id"], server=its["server"], url=its["url"], **visit)
        finally:
            shop.asks("ends", id=its["id"])
        return said | {"installs_s": its["installs_s"], "known_s": known_s}

    def vite():
        change = {"file": "main.js", "words": VITE["main.js"].replace("first", "second")}
        serves = {"files": VITE, "command": ["npx", "vite", "--host", "0.0.0.0"], "port": 5173, "memoryMb": min(state["ceiling_mb"], 512)}
        said = developed("vite", change, **serves)
        is_so("the script before and after", ["'first'" in said["before"], "'second'" in said["after"]], [True, True])
        return {name: said[name] for name in ("installs_s", "known_s", "listens_s", "told_s")}

    def next_js():
        change = {"file": "app/page.js", "words": NEXT_PAGE.replace("first", "second"), "field": "word", "value": "said by a visitor"}
        serves = {"files": NEXT, "command": ["npx", "next", "dev", "--port", "3000"], "port": 3000, "asLocalhost": True, "memoryMb": NEXT_MB}
        said = developed("next", change, **serves)
        is_so("the page before", ["first" in said["before"], "nothing" in said["before"]], [True, True])
        is_so("what its form has sent", [said["sent"], "said by a visitor" in said["then"]], [200, True])
        is_so("whether its script hears something", said["heard"] > 0, True)
        return {name: said[name] for name in ("installs_s", "known_s", "listens_s", "changes_s")}

    if state.get("ceiling_mb"):
        step("a page on Vite's development server changes while somebody looks at it", vite)
    if state.get("ceiling_mb", 0) >= NEXT_MB:
        step("a page on Next.js's development server, which knows no other name than localhost", next_js)

    def closed():
        """What stays closed, also with the internet: the project, its server and its networks."""
        places = drive.on_machine("sh", "-c", PLACES).split()
        # They are real: somebody on the server itself gets a connection to many of them.
        there = json.loads(drive.on_machine("sh", "-c", 'echo "$1" | python3 -I -B -c "$2"', "sh", json.dumps(places), REACHES, timeout=120))["open"]
        if len(there) < 4:
            raise RuntimeError(f"only {there} answer on the server itself")
        names = [f"{state['project']['ref']}.apps.{drive.DOMAIN}:443", "web.internal:8080", "db.oxarium.internal:5432"]
        # Only the DNS server that sandboxes ask is open to them, and nothing else of it.
        there = [place for place in there if place != f"{from_git.FORGES_NAME_SERVER}:53"]
        others = [*there, "10.0.2.2:5000", "169.254.169.254:80", *names, "pypi.org:443"]
        looks = lambda internet: json.loads(shop.runs_for(  # noqa: E731
            me, command=["python", "-c", REACHES], stdin=json.dumps(others), internet=internet, timeout_s=120)["stdout"])
        is_so("what one with the internet reaches", looks(True)["open"], ["pypi.org:443"])
        without = looks(False)
        is_so("what one without it reaches", without["open"], [])
        # Two beside each other, and the project's own code beside them.
        listens = shop.runs_for(me, command=["hostname", "-i"], keep_s=300)
        try:
            path, address = f"/v1/sandboxes/{listens['sandbox_id']}", listens["stdout"].split()[0]
            me.call("POST", f"{path}/commands", {"command": ["python", "-m", "http.server", "5173"], "detach": True})
            target = json.dumps([f"{address}:5173"])
            inside = 'for i in 1 2 3 4 5 6 7 8 9 10; do curl -fsS -o /dev/null http://localhost:5173/ && exit 0; sleep 1; done; exit 1'
            own = me.call("POST", f"/v1/environments/{shop.environment}/sandboxes/run", {"sandbox_id": listens["sandbox_id"], "command": ["sh", "-c", inside]})
            is_so("its own server", own["exit_code"], 0)
            beside = json.loads(shop.runs_for(me, command=["python", "-c", REACHES], stdin=target, internet=True)["stdout"])["open"]
            is_so("another sandbox", beside, [])
            is_so("the project's own code", shop.run(f"nc -z -w 3 {address} 5173 && echo open || echo closed"), "closed\n")
        finally:
            me.call("DELETE", f"/v1/sandboxes/{listens['sandbox_id']}")
        return {"addresses": len(others), "without_internet_s": without["seconds"]}

    step("a sandbox reaches nothing of the server, of the project or of another one", closed)

    def leaves():
        said = shop.asks("leaves", user="gone")
        is_so("whoever leaves", [said["left"], said["begun"], said["made"]], [["AbortError", "AbortError"], True, 1])
        return {name: said[name] for name in ("command_ends_s", "sandbox_ends_s")}

    step("a visitor who goes away ends the command, and the sandbox that was made for it", leaves)

    def quiet():
        """Nothing in between hangs up on an answer that takes longer than a router waits."""
        sleeps = {"command": ["sh", "-c", "sleep 75; echo late"]}
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            code = pool.submit(shop.asks, "run", timeoutS=120, **sleeps)
            person = pool.submit(shop.runs_for, me, timeout_s=120, **sleeps)
            is_so("both answers", [code.result()["stdout"], person.result()["stdout"]], ["late\n", "late\n"])

    step("a command that says nothing for 75 seconds has its answer", quiet)

    def large():
        """The most that one file may have. The console hands it on piece by piece."""
        service = shop.services()[0]
        size = {"cpu_millis": service["resources"]["cpu_millis"], "memory_bytes": APP_MIB << 20}
        me.call("PATCH", f"/v1/environments/{shop.environment}/services/{service['service_id']}", {"resources": size})
        shop.restart()
        said, console = most_of("oxarium-backend", lambda: shop.asks("file", mb=100))
        is_so("what came back", said["same"], True)
        if console[1] - console[0] > KEEPS_MIB:
            raise RuntimeError(f"the console has taken {console[1] - console[0]:.0f} MiB more for it")
        return {"up_s": said["up_s"], "down_s": said["down_s"], "console_mib": console}

    step("a file of 100 MB goes in and comes back", large)

    def terminal():
        said = shop.asks("terminal")
        is_so("how it has ended", [said.get("ended"), said["code"]], [{"exit_code": 5, "problem": None}, 1000])
        is_so("its size", "30 100" in said["shown"], True)

    step("the project's code opens a terminal in one", terminal)

    def preview():
        """It has a key of its own, and nothing of production's."""
        made = shop.deploy(preview={"branch": "try"})
        there = Agent(me, shop.project, made["environment_id"])
        at = there.has()["at"]
        if "/preview/" not in at:
            raise RuntimeError(f"the preview's code calls {at}")
        is_so("its first call", there.asks("run", command=["echo", "of the preview"])["stdout"], "of the preview\n")
        its, own = there.asks("stays", user="preview", timeoutS=600), shop.asks("stays", user="production", timeoutS=600)
        try:
            is_so("its own one", there.asks("looks", id=its["id"], command=its["command"])["clock"], "running")
            refused("production's, asked by the preview", lambda: there.asks("looks", id=own["id"], command=own["command"]), "not_found")
            refused("the preview's, asked by production", lambda: shop.asks("looks", id=its["id"], command=its["command"]), "not_found")
        finally:
            shop.asks("ends", id=own["id"])
        # It goes with everything that runs in it.
        me.call("DELETE", f"/v1/environments/{there.environment}")
        began = time.monotonic()
        drive.wait("nothing of the preview's sandbox is left", lambda: not apps.left_over({its["id"]}), apps.GONE_S, 2)
        return {"gone_s": round(time.monotonic() - began)}

    step("a preview's code has a key of its own and sees only its own, which go with it", preview)

    def by_oxa():
        os.makedirs("laptop/ignored", exist_ok=True)
        os.makedirs("laptop-home", exist_ok=True)
        files = {"main.py": SCRIPT, "data.csv": CSV, ".gitignore": "ignored/\n", "ignored/large": "x", ".env": "PASSWORD=of-the-laptop\n"}
        for name, text in files.items():
            with open(f"laptop/{name}", "w") as f:
                f.write(text)
        source = ["sandbox", "run", "--source", "laptop"]
        is_so("a directory", oxa(state, *source, "--collect", "out/*", "--into", "back", "--", "python", "main.py"), ANSWER)
        is_so("what came back", json.load(open("back/out/answer.json")), {"total": 42})
        with open("back/out/chart.png", "rb") as f:
            is_so("the picture that came back", f.read(4)[1:].decode(), "PNG")
        lists = oxa(state, *source, "--", "sh", "-c", "ls -A; exit 7", code=7).split()
        is_so("what went in", sorted(lists), [".gitignore", "data.csv", "main.py"])
        first = json.loads(oxa(state, "--json", "sandbox", "run", "--keep", "5m", "-i", "--", "sh", "-c", "cat > note", stdin="a note\n"))
        id = first["sandbox_id"]
        is_so("the next command in the same one", oxa(state, "sandbox", "run", "--in", id, "--", "cat", "note"), "a note\n")
        if not re.search(rf"^{id}\s+running\s", oxa(state, "sandbox", "ls"), re.M):
            raise RuntimeError("the list does not show it")
        oxa(state, "sandbox", "end", id)
        listed = {one["id"]: one["state"] for one in json.loads(oxa(state, "--json", "sandbox", "ls"))["data"]}
        is_so("its end", listed.get(id), "ended")
        served = json.loads(oxa(state, "--json", *source, "--port", "8000", "--", "python", "-m", "http.server", "8000"))
        data = lambda: apps.Page().open(f"{served['address']}/data.csv", x_oxarium_sandbox_key=served["key"])  # noqa: E731
        drive.wait("the address that it prints", lambda: data() == (200, CSV), 20, 0.2)
        oxa(state, "sandbox", "end", served["sandbox_id"])

    step("`oxa sandbox run`: a directory goes in, files come back, the exit code is the command's", by_oxa)

    def by_agent():
        tools, where = Tools(state), {"project": state["project"]["id"]}
        try:
            offered = {tool["name"] for tool in tools.ask("tools/list", {})["tools"]}
            if missing := {"sandbox_run", "sandbox_file", "sandbox_end"} - offered:
                raise RuntimeError(f"not offered: {missing}")
            ran, pictures = tools.call("sandbox_run", command=["python", "main.py"], files={"main.py": SCRIPT, "data.csv": CSV}, collect=["out/*"], **where)
            is_so("what it ran", [ran["status"], ran["exit_code"], ran["stdout"], len(ran["files"])], ["ended", 0, ANSWER, 2])
            is_so("what it sees", [[p["mimeType"], base64.b64decode(p["data"])[1:4].decode()] for p in pictures], [["image/png", "PNG"]])
            box, _ = tools.call("sandbox_run", command=["sh", "-c", "echo one > note"], keep_seconds=300, **where)
            of_it = {"sandbox_id": box["sandbox_id"]}
            is_so("a file", tools.call("sandbox_file", path="note", **of_it)[0]["text"], "one\n")
            tools.call("sandbox_file", path="note", content="two\n", **of_it)
            is_so("a changed file", tools.call("sandbox_run", command=["cat", "note"], **of_it, **where)[0]["stdout"], "two\n")
            is_so("its end", tools.call("sandbox_end", **of_it)[0]["status"], "ended")
            serves = {"command": ["python", "-m", "http.server", "8000"], "files": {"index.html": "shown\n"}, "port": 8000}
            shown, _ = tools.call("sandbox_run", **serves, **where)
            drive.wait("the page that it shows somebody", lambda: apps.Page().open(shown["url"]) == (200, "shown\n"), 20, 0.2)
            tools.call("sandbox_end", sandbox_id=shown["sandbox_id"])
        finally:
            tools.close()

    step("an agent runs code with its tools, and sees the picture that came out", by_agent)

    def restarts():
        """The server's own services start again, as with an upgrade. What runs in a sandbox does not notice."""
        its = kept["stays"] = shop.asks("stays", user="stays", timeoutS=7200)

        def ask():
            return shop.asks("looks", id=its["id"], command=its["command"])

        def looks():
            seen = {}
            drive.wait("the sandbox answers", lambda: seen.update(quietly(ask) or {}) or seen, 120, 1)
            return seen

        before = looks()
        for unit in ("oxarium-node", "oxarium-backend"):
            time.sleep(3)
            drive.on_machine("systemctl", "restart", unit, timeout=120)
            time.sleep(3)
            now = looks()
            is_so(f"after a restart of {unit}", [now["state"], now.get("clock"), now.get("exitCode")], ["running", "running", 0])
            if now["ticks"] < before["ticks"] + 4:
                raise RuntimeError(f"its program has written {now['ticks']} lines, and {before['ticks']} before {unit} was started again")
            before = now

    step("a sandbox runs on while the server's own services start again", restarts)

    def many():
        """One after the other and beside each other. More than fit at once wait until there is room."""
        at_once = max(1, (state.get("ceiling_mb", 256) - SMALL_MB) // SMALL_MB)  # the one that stays has its part
        units = ("oxarium-backend", "oxarium-node")
        before = [round(of(unit), 1) for unit in units]
        shop.waited = 0
        one = shop.asks("rows", count=20, atOnce=1, memoryMb=SMALL_MB)
        is_so("how often one after the other found no room", shop.waited, 0)
        beside = shop.asks("rows", count=30, atOnce=min(at_once + 2, 8), memoryMb=SMALL_MB)
        waits, after = shop.waited, [round(of(unit), 1) for unit in units]
        return {
            "one_at_a_time_s": [round(statistics.median(one), 2), round(one[-1], 2)],
            "beside_each_other_s": [round(statistics.median(beside), 2), round(beside[-1], 2)],
            "had_to_come_again": waits,
            "console_mib": [before[0], after[0]],
            "agent_mib": [before[1], after[1]],
        }

    step("fifty of them, and some at the same time", many)

    def nothing_left():
        """What has ended is gone from the machine, and nothing of what went in or came out stands anywhere."""
        ended = {one["id"] for one in shop.all_of_them() if one["state"] == "ended"}
        if len(ended) < 60:
            raise RuntimeError(f"the console knows {len(ended)} of them only")
        drive.wait("nothing is left of those that have ended", lambda: not apps.left_over(ended), 60, 2)
        # As it is, and as bytes stand in a copy of a database and in JSON.
        forms = {f: what for what, w in WORDS.items() for f in (w, w.encode().hex(), base64.b64encode(w.encode()).decode()[:40])}
        looks = f'({addons.LOGGED}; {addons.KEPT}) | grep -oF "$1" | sort -u; grep -rlsF --exclude-dir=containerd "$1" /var/lib/oxarium-node /run/oxarium-node'
        found = drive.on_machine("sh", "-c", looks, "sh", "\n".join(forms), timeout=300).splitlines()
        if found:
            raise RuntimeError(f"a log, the control plane's database or a file has what was in {sorted({forms.get(line, line) for line in found})}")
        return {"ended": len(ended)}

    step("nothing of them is left on the machine, in a log or in the database", nothing_left)
    state["sandboxes"] = {"stays": kept.get("stays")}
    with os.fdopen(os.open(state_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(state, f)


# ---------------------------------------------------------------- after the restart of the machine


def after(state_path, out_path):
    state = json.load(open(state_path))
    if "sandboxes" not in state:
        return True  # the steps before have said why
    me, stays = apps.owner(state), state["sandboxes"]["stays"]
    shop = Agent(me, state["project"])

    def none_again():
        if stays:
            said = drive.wait("its end", lambda: (now := me.call("GET", f"/v1/sandboxes/{stays['id']}"))["state"] == "ended" and now, 240, 2)
            is_so("why it has ended", said["end"], "server_restarted")
            drive.wait("nothing of it is left", lambda: not apps.left_over({stays["id"]}), 120, 2)
        shop.url()
        next_one = shop.asks("run", command=["echo", "after"])
        is_so("the next one", next_one["stdout"], "after\n")
        return {"next_s": next_one["seconds"]}

    def with_its_project():
        its = shop.asks("stays", user="last", timeoutS=3600)
        ids = {one["id"] for one in shop.all_of_them()}
        if its["id"] not in ids:
            raise RuntimeError("the list does not have the one that runs")
        apps.remove(me, state["project"])
        drive.wait("nothing is left of any of them", lambda: not apps.left_over(ids), apps.GONE_S, 3)
        is_so("those that the console still counts", apps.platform("SELECT count(*) FROM instances WHERE kind = 'sandbox'"), "0")
        return {"of": len(ids)}

    ok = apps.step(out_path, "after a restart of the machine none is started again, and the next one runs", none_again)
    ok &= apps.step(out_path, "a project that is deleted takes the one with it that still runs", with_its_project)
    return not ok


if __name__ == "__main__":
    apps.names_lead_to_the_edge()
    sys.exit(1 if {"run": run, "after": after}[sys.argv[1]](*sys.argv[2:]) else 0)
