#!/usr/bin/env python3
"""Realtime on the installed server, as an app has it that was written with supabase-js: the guide's examples (docs/realtime.md) as they
stand there, in pages of a browser (realtime.mjs). The part `realtime` of apps.sh (README.md beside this file).

    realtime.py run STATE.json OUT.jsonl      the switch, the guide's examples, private channels only, restarts of the server's services,
                                              a database that sleeps, a few hundred who listen, and switched off again
    realtime.py after STATE.json OUT.jsonl    after a restart of the machine: whoever was signed in hears again. Then the project is
                                              deleted, and its address answers nobody

env: as apps.py, and BROWSER_DIR, as realtime.mjs has it. Passwords, tokens and keys are made here or by the server and never printed.
"""
import json
import os
import re
import secrets
import socket
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "one-server")]
import apps  # noqa: E402 - the client of the store
import drive  # noqa: E402 - the gate's own client

CROWD = 300  # who look at a page and do nothing: within what a server with 1 GB takes, and one address on it
SLEEP_S = 60  # the least that a database may wait before it sleeps
DATA, ROUTER = "oxa-data", "oxarium-http-router"
DATA_MIB = 96  # what the service of the Data API may take while a project has Realtime on
# What the guide's examples leave to the app: its tables, and who may do what with a room's messages.
IN_ROOM = "room IN (SELECT m.room FROM members m WHERE m.person = (SELECT auth.uid()))"
TABLES = f"""
CREATE TABLE members (room bigint NOT NULL, person uuid NOT NULL, PRIMARY KEY (room, person));
CREATE TABLE messages (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, room bigint NOT NULL, text text NOT NULL,
  author uuid NOT NULL DEFAULT auth.uid());
ALTER TABLE members ENABLE ROW LEVEL SECURITY;
ALTER TABLE messages ENABLE ROW LEVEL SECURITY;
CREATE POLICY own ON members FOR SELECT TO authenticated USING (person = (SELECT auth.uid()));
CREATE POLICY hear ON messages FOR SELECT TO authenticated USING ({IN_ROOM});
CREATE POLICY say ON messages FOR INSERT TO authenticated WITH CHECK (author = (SELECT auth.uid()) AND {IN_ROOM});
CREATE POLICY change ON messages FOR UPDATE TO authenticated USING (author = (SELECT auth.uid()));
CREATE POLICY forget ON messages FOR DELETE TO authenticated USING (author = (SELECT auth.uid()))
"""
ALL_CHANGES = {"event": "*", "schema": "public", "table": "messages"}


def guide():
    """The guide's examples by their language, in their order."""
    found = {}
    page = open(os.path.join(HERE, "..", "..", "docs", "realtime.md")).read()
    for language, code in re.findall(r"^```(\w+)\n(.*?)^```", page, re.S | re.M):
        found.setdefault(language, []).append(code)
    return found


def statements(sql):
    """Each of them alone, as the console's editor takes them. What is between $$ stays whole."""
    return [one.strip() for one in re.findall(r"(?:\$\$.*?\$\$|[^;$])+", sql, re.S) if one.strip()]


def is_so(what, there, expected):
    if there != expected:
        raise RuntimeError(f"{what}: {json.dumps(there)[:400]}, and not {json.dumps(expected)[:200]}")


def quietly(ask):
    """What it says, or None while nobody answers."""
    try:
        return ask()
    except OSError:
        return None


def timed(fn):
    began = time.monotonic()
    done = fn()
    return done, round(time.monotonic() - began, 1)


def holds(program):
    """The memory of the server's program of that name (MiB). The kernel keeps fifteen letters of a name."""
    said = drive.on_machine("sh", "-c", 'for p in $(pgrep -x "$1"); do cat "/proc/$p/smaps_rollup"; done', "sh", program[:15])
    kib = [int(n) for n in re.findall(r"^Pss:\s+(\d+)", said, re.M)]
    if not kib:
        raise RuntimeError(f"{program} does not run")
    return round(sum(kib) / 1024, 1)


class Pages:
    """The app's pages, one for each person, and the crowd (realtime.mjs)."""

    def __init__(self, url, key):
        self.url, self.key, self.from_ = url, key, {}
        self.program = subprocess.Popen(["node", os.path.join(HERE, "realtime.mjs")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def ask(self, who, what, *given):
        """`who` is a person's page, or None for the crowd."""
        self.program.stdin.write(json.dumps({"who": who, "what": what, "with": given}) + "\n")
        self.program.stdin.flush()
        said = json.loads(self.program.stdout.readline() or '{"error": "the pages are gone"}')
        if "error" in said:
            raise RuntimeError(f"{who or 'the crowd'}, {what}: {said['error']}")
        return said["is"]

    def begin(self, *people):
        """Their pages are opened anew. Whoever was signed in still is."""
        for who in people:
            self.ask(who, "begin", self.url, self.key)
            self.from_[who] = 0

    def from_here(self):
        """What they have heard until now does not count any more."""
        self.from_ = {who: len(self.ask(who, "heard", 0)) for who in self.from_}

    def heard(self, who, kind, /, **like):
        return [one for one in self.ask(who, "heard", self.from_[who]) if one["kind"] == kind and like.items() <= one.items()]

    def hears(self, who, kind, /, seconds=10, **like):
        """The first of that kind and content. The time that it came is in it."""
        try:
            return drive.wait("", lambda: self.heard(who, kind, **like), seconds, 0.05)[0]
        except RuntimeError:
            there = json.dumps(self.ask(who, "heard", self.from_[who])[-6:])[:900]
            raise RuntimeError(f"{who} does not hear {kind} {json.dumps(like)} within {seconds} s, but {there}") from None

    def joins(self, who, topic, **how):
        """In the channel, and with `changes` what the table does is told from now on."""
        said = self.ask(who, "join", topic, how)
        is_so(f"{who} joins {topic}", said["status"], "SUBSCRIBED")
        if "changes" in how:
            self.hears(who, "system", topic=topic, status="ok")

    def ends(self, who, topic, seconds=30):
        """When it was over with a channel that was joined."""
        def over():
            return [one for one in self.heard(who, "status", topic=topic) if one["status"] != "SUBSCRIBED"]

        return drive.wait(f"the end of {topic} for {who}", over, seconds, 0.05)[0]["at"]

    def signs(self, who, name, *given):
        said = self.ask(who, "auth", name, *given)
        if said["error"]:
            raise RuntimeError(f"{who}, {name}: {said['error']}")
        return said

    def signs_up(self, who, email, password):
        since = drive.mailed_since()
        said = self.signs(who, "signUp", {"email": email, "password": password})
        if not said["session"]:
            code = drive.wait("the code by mail", lambda: drive.newest_code(email, since), 60, 1)
            said = self.signs(who, "verifyOtp", {"email": email, "token": code, "type": "signup"})
        return said["id"]

    def writes(self, who, text, room=1):
        """A message in the table, as the app writes one."""
        said = self.ask(who, "data", f"(c) => c.from('messages').insert({json.dumps({'room': room, 'text': text})}).select().single()")
        is_so(f"{who} writes a message", said["error"], None)
        return said

    def closes(self):
        self.program.stdin.close()
        self.program.wait(30)


class App:
    """The project of the app, as its owner has it in the console."""

    def __init__(self, state):
        self.state, self.its = state, state.setdefault("realtime", {})
        self.signed_in = None

    @property
    def me(self):
        """What opens something needs a sign-in of the last ten minutes."""
        if self.signed_in is None or time.monotonic() - self.signed_in[1] > 480:
            self.signed_in = apps.owner(self.state), time.monotonic()
        return self.signed_in[0]

    @property
    def host(self):
        return f"{self.its['ref']}.apps.{drive.DOMAIN}"

    def is_made(self):
        me, workspace = self.me, self.state["workspace"]
        project = me.call("POST", f"/v1/workspaces/{workspace}/projects", {"name": "Talk"})
        environment = apps.environment_of(me, project)
        me.call("POST", f"/v1/environments/{environment}/database")
        self.its |= {"id": project["id"], "name": project["name"], "ref": project["ref"], "environment": environment}
        self.its["database"] = drive.wait("the database", lambda: self.database()["status"] == "ready" and self.database(), 600)["id"]
        me.call("PUT", f"/v1/workspaces/{workspace}/auth", drive.SIGN_IN)
        drive.wait("sign-in", lambda: me.call("GET", f"/v1/workspaces/{workspace}/auth")["state"] == "ready", 600)
        # Its pages are nowhere on this server, so somebody says where a link by mail may lead.
        me.call("PATCH", f"/v1/projects/{project['id']}/auth", {"redirect_uris": ["https://app.example.test/"]})

    def database(self):
        return self.me.call("GET", f"/v1/environments/{self.its['environment']}/database")

    def sql(self, statement, expect=(200,)):
        return self.me.call("POST", f"/v1/databases/{self.its['database']}/query", {"sql": statement, "read_only": False}, expect)

    def switches(self, **change):
        """The seconds until the project's database has it."""
        path = f"/v1/projects/{self.its['id']}/data-api"
        me, began = self.me, time.monotonic()
        me.call("PATCH", path, change)
        drive.wait("the Data API in the database", lambda: all(one["state"] == "on" for one in me.call("GET", path)["environments"]), 180, 1)
        return round(time.monotonic() - began, 1)

    def opens(self):
        """The status with which a page's WebSocket is answered."""
        asks = f"GET /realtime/v1/websocket?apikey={self.its['ref']}&vsn=2.0.0 HTTP/1.1\r\nHost: {self.host}\r\nConnection: Upgrade\r\n" \
            "Upgrade: websocket\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n"
        with socket.create_connection((os.environ["EDGE"], 443), 10) as plain, drive.tls().wrap_socket(plain, server_hostname=self.host) as its:
            its.sendall(asks.encode())
            return int(its.recv(64).split()[1])

    def sends(self, topic, closed=False):
        """The status with which a message over HTTP is answered that has only the key of the app's pages."""
        body = json.dumps({"messages": [{"topic": topic, "event": "news", "payload": {}, "private": closed}]}).encode()
        asked = urllib.request.Request(f"https://{self.host}/realtime/v1/api/broadcast", body,
                                       {"apikey": self.its["ref"], "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(asked, timeout=30, context=drive.tls()) as answer:
                return answer.status
        except urllib.error.HTTPError as error:
            return error.code


def healthy():
    """Whether anything on the machine went wrong meanwhile that no page has seen."""
    ended = drive.on_machine("sh", "-c", "journalctl --no-pager -k -o cat | grep -c 'oom-kill:' || true")
    is_so("what the kernel has ended for memory", int(ended), 0)
    broke = drive.on_machine("sh", "-c", "cat /var/log/oxarium-node/*.log 2>/dev/null | grep -a 'panicked at' | tail -n 3 || true")
    is_so("a service that broke off", broke, "")
    return {f"{program}_mib": holds(program) for program in (DATA, ROUTER)}


def run(state_path, out_path):
    state = json.load(open(state_path))
    app, code = App(state), guide()
    first, private = code["js"]

    def step(what, fn):
        return apps.step(out_path, what, fn)

    def begins():
        """The first project of the server that has it starts the service."""
        app.is_made()
        before = app.opens()
        if before == 101:
            raise RuntimeError("it opens before anybody has switched something on")
        has_it = app.switches(enabled=True, realtime=True, server_bypasses_rls=True)
        _, more = timed(lambda: drive.wait("the first socket", lambda: app.opens() == 101, 60, 0.5))
        for statement in statements(TABLES) + [one for block in code["sql"] for one in statements(block)]:
            app.sql(statement)
        return {"before": before, "in_the_database_s": has_it, "then_it_opens_s": more}

    if not step("Realtime is switched on, and the guide's SQL runs as it stands", begins):
        return True
    pages = Pages(f"https://{app.host}", app.its["ref"])
    people = {who: (f"{who}-{secrets.token_hex(4)}@{drive.DOMAIN}", secrets.token_urlsafe(18)) for who in ("ada", "bob", "eve")}

    def signed_up():
        pages.begin(*people)
        ids = {who: pages.signs_up(who, *people[who]) for who in people}
        app.sql(f"INSERT INTO members VALUES (1, '{ids['ada']}'), (1, '{ids['bob']}')")
        app.its["people"] = {who: people[who] for who in ("ada", "bob")}

    if not step("three people sign up, and two of them are members of a room", signed_up):
        return True

    def example():
        """All three run it one after the other, so each hears those that come later."""
        there = []
        for who in people:
            pages.ask(who, "example", first, who)
            for other in there:
                pages.hears(other, "typing", who=who)
            there.append(who)
            for other in there:
                pages.hears(other, "online", who=sorted(there))
        time.sleep(2)  # the changes of a table are told a moment after the channel's own answer
        told, answered = [], []
        for n in range(10):
            said = pages.writes("ada", f"example {n}")
            heard = pages.hears("bob", "row", row=said["data"])
            told.append(heard["at"] - said["began"])
            answered.append(said["answered"] - said["began"])
            pages.hears("ada", "row", row=said["data"])
        is_so("the rows that eve hears, who is no member", pages.heard("eve", "row"), [])
        return {"from_the_insert_ms": statistics.median(told), "the_insert_itself_ms": statistics.median(answered)}

    step("the guide's first example in three pages: who types, who is there, and rows only for who may read them", example)

    def rows():
        pages.begin("ada", "bob", "eve")
        for who in ("bob", "eve"):
            pages.joins(who, "changes", changes=ALL_CHANGES)
        row = pages.writes("ada", "first")["data"]
        pages.hears("bob", "change", event="INSERT", row=row)
        changed = pages.ask("ada", "data", f"(c) => c.from('messages').update({{ text: 'second' }}).eq('id', {row['id']})")
        is_so("a change by its writer", changed["error"], None)
        pages.hears("bob", "change", event="UPDATE", row=row | {"text": "second"}, old={"id": row["id"]})
        deleted = pages.ask("ada", "data", f"(c) => c.from('messages').delete().eq('id', {row['id']})")
        is_so("the deletion", deleted["error"], None)
        for who in ("bob", "eve"):
            pages.hears(who, "change", event="DELETE", old={"id": row["id"]})
        is_so("what eve hears of it", [one["event"] for one in pages.heard("eve", "change")], ["DELETE"])

    step("a row is written, changed and deleted: who may not read it hears only that its key is gone", rows)

    def closed():
        pages.begin("ada", "bob", "eve")
        for who in ("ada", "bob"):
            pages.joins(who, "room-1", code=private)
        said = pages.ask("eve", "join", "room-1", {"code": private})
        is_so("eve joins", said["status"], "CHANNEL_ERROR")
        if "Unauthorized" not in (said["message"] or ""):
            raise RuntimeError(f"eve is not told why: {said['message']}")
        pages.ask("eve", "leave")
        pages.ask("ada", "say", "room-1", "hello", {"n": 1})
        pages.hears("bob", "message", event="hello", payload={"n": 1})
        pages.signs("bob", "signOut")
        pages.ends("bob", "room-1", 10)
        pages.ask("ada", "say", "room-1", "hello", {"n": 2})
        time.sleep(1)
        is_so("what bob hears after signing out", pages.heard("bob", "message", payload={"n": 2}), [])
        pages.signs("bob", "signInWithPassword", dict(zip(("email", "password"), people["bob"])))

    step("a private channel: members talk, somebody else is told that they may not, and signing out ends it", closed)

    def from_the_database():
        pages.begin("ada", "bob")
        pages.joins("bob", "room-1", code=private)
        said = pages.writes("ada", "by the trigger")
        heard = pages.hears("bob", "message", event="INSERT")
        is_so("the row that the trigger tells", heard["payload"]["record"], said["data"])
        app.sql("SELECT realtime.send('{\"text\": \"Hi\"}', 'news', 'room-1')")
        pages.hears("bob", "message", event="news")
        app.sql("DO $$ BEGIN PERFORM realtime.send('{}', 'never', 'room-1'); RAISE EXCEPTION 'no'; END $$", expect=(422,))
        app.sql("SELECT realtime.send('{}', 'last', 'room-1')")
        pages.hears("bob", "message", event="last")
        is_so("a message of a transaction that was rolled back", pages.heard("bob", "message", event="never"), [])
        return {"from_the_insert_ms": heard["at"] - said["began"]}

    step("messages from the database: the guide's trigger, and one that is rolled back is never sent", from_the_database)

    def from_a_server():
        """The guide's line for a shell. It asks as any server does, but finds the machine and its CA in curl's own settings."""
        key = app.me.call("POST", f"/v1/environments/{app.its['environment']}/auth/secret-key/rotate")["secret_key"]
        os.makedirs("curl-home", exist_ok=True)
        with open("curl-home/.curlrc", "w") as f:
            f.write(f'cacert = "{os.environ["CA"]}"\nresolve = "{app.host}:443:{os.environ["EDGE"]}"\nfail-with-body\nsilent\nshow-error\n')
        known = {"PATH": os.environ["PATH"], "CURL_HOME": os.path.abspath("curl-home"),
                 "OXARIUM_API_URL": f"https://{app.host}", "OXARIUM_SECRET_KEY": key}

        def sent():
            """The key counts a moment after it was made."""
            done = subprocess.run(["sh", "-c", code["sh"][0]], env=known, capture_output=True, text=True, timeout=60)
            return done.returncode == 0

        pages.begin("bob")
        pages.joins("bob", "room-1", code=private)
        drive.wait("the guide's call from a server", sent, 30, 1)
        pages.hears("bob", "message", event="news", payload={"text": "Hi"})
        is_so("a message for a private channel with the pages' own key", app.sends("room-1", closed=True), 202)
        time.sleep(1)
        is_so("how often bob has heard it", len(pages.heard("bob", "message", event="news")), 1)

    step("the guide's message from a server reaches a private channel, and one with the public key does not", from_a_server)

    def private_only():
        pages.begin("ada", "bob")
        for who in ("ada", "bob"):
            pages.joins(who, "room-1", code=private)
        pages.joins("ada", "hall")
        began = time.time() * 1000
        app.switches(realtime_private_only=True)
        ended = pages.ends("ada", "hall")
        why = pages.hears("ada", "system", topic="hall")["message"]
        said = pages.ask("bob", "join", "hall", {})
        is_so("bob joins a public one", said["status"], "CHANNEL_ERROR")
        is_so("a public message over HTTP", app.sends("hall"), 403)
        pages.ask("ada", "say", "room-1", "still", {})
        pages.hears("bob", "message", event="still")
        app.switches(realtime_private_only=False)
        pages.begin("bob")
        drive.wait("bob in a public one", lambda: pages.ask("bob", "join", "hall", {})["status"] == "SUBSCRIBED" or pages.ask("bob", "leave"), 30, 1)
        return {"ended_ms": round(ended - began), "says": why, "to_who_comes": said["message"]}

    step("private channels only: the public ones end and are refused, the others go on, and back again", private_only)
    # Later the service is ended: until it is back the edge answers itself, without the headers that a browser wants.
    step("the browser has refused no call", lambda: is_so("refused", pages.ask(None, "refused"), []))

    def restarts():
        """Its own services start again, as with an upgrade. Two people talk on, and nothing gets lost."""
        pages.begin("ada", "bob")
        for who in ("ada", "bob"):
            pages.joins(who, "room-1", code=private, changes=ALL_CHANGES)
        said, slowest = 0, 0
        for unit in ("oxarium-node", "oxarium-backend"):
            over = threading.Thread(target=drive.on_machine, args=("systemctl", "restart", unit), kwargs={"timeout": 120})
            over.start()
            until = time.monotonic() + 12
            while over.is_alive() or time.monotonic() < until:
                said += 1
                began = time.time() * 1000
                pages.ask("ada", "say", "room-1", "talk", {"n": said})
                slowest = max(slowest, pages.hears("bob", "message", 5, event="talk", payload={"n": said})["at"] - began)
                time.sleep(0.3)
            row = pages.writes("ada", f"while {unit} starts")["data"]
            pages.hears("bob", "change", event="INSERT", row=row)
        for who in ("ada", "bob"):
            is_so(f"the channel of {who}", [one["status"] for one in pages.heard(who, "status")], ["SUBSCRIBED"])
        return {"messages": said, "slowest_ms": round(slowest)}

    step("people talk on while the agent and the console start again", restarts)

    def comes_back():
        """The service itself ends without a word. The pages come back by themselves, and hear all of it again."""
        pages.from_here()
        drive.on_machine("pkill", "-KILL", "-x", DATA)
        began, n = time.monotonic(), 0

        def talks():
            nonlocal n
            n += 1
            pages.ask("ada", "say", "room-1", "again", {"n": n})
            time.sleep(0.5)
            return pages.heard("bob", "message", event="again", payload={"n": n})

        drive.wait("bob hears ada again", talks, 90, 0.2)
        took = round(time.monotonic() - began, 1)
        pages.hears("bob", "system", 30, status="ok")
        row = pages.writes("ada", "after it")["data"]
        pages.hears("bob", "change", event="INSERT", row=row)
        return {"again_after_s": took}

    step("the service of the Data API is ended, and the pages are back by themselves", comes_back)

    def sleeps():
        pages.begin("ada", "bob")  # their channels are gone with their pages
        app.me.call("PATCH", f"/v1/admin/databases/{app.its['database']}", {"sleep_after_s": SLEEP_S})
        pages.joins("ada", "hall")
        time.sleep(SLEEP_S + 50)
        is_so("the database while somebody is in a channel", app.database()["status"], "ready")
        pages.ask("ada", "leave")
        _, slept = timed(lambda: drive.wait("the database's sleep", lambda: app.database()["status"] == "sleeping", 300, 2))
        _, woke = timed(lambda: pages.joins("bob", "room-1", code=private, changes=ALL_CHANGES))
        row = pages.writes("ada", "good morning")["data"]
        pages.hears("bob", "change", event="INSERT", row=row)
        app.me.call("PATCH", f"/v1/admin/databases/{app.its['database']}", {"sleep_after_s": None})
        return {"asleep_after_s": slept, "joined_after_s": woke}

    step("the database sleeps only after the last one has left, and wakes for the next one", sleeps)

    def many():
        """So many pages that are open and quiet. What they cost, and what a message and a row take to all of them."""
        pages.begin("ada")
        token = pages.ask("ada", "token")
        place = {"host": app.host, "path": "/rest/v1/messages?select=id,text&order=id.desc&limit=10",
                 "headers": {"apikey": app.its["ref"], "authorization": f"Bearer {token}"}}
        pages.ask(None, "calls", 50, place)
        alone, before = pages.ask(None, "calls", 300, place), {program: holds(program) for program in (DATA, ROUTER)}
        joined = pages.ask(None, "gather", CROWD, {"host": app.host, "key": app.its["ref"], "token": token, "changes": ALL_CHANGES})
        is_so("how many of them are in the channel", joined["heard"], CROWD)
        time.sleep(3)
        among, beside = {program: holds(program) for program in (DATA, ROUTER)}, pages.ask(None, "calls", 300, place)
        words = [pages.ask(None, "tells", f"word-{secrets.token_hex(6)}") for _ in range(5)]
        told = []
        for _ in range(5):
            word = f"row-{secrets.token_hex(6)}"
            pages.ask(None, "listens", word)
            told.append(pages.ask(None, "hears", word, pages.writes("ada", word)["began"]))
        for what, those, of in (("a message", words, CROWD - 1), ("a row", told, CROWD)):
            is_so(f"how many hear {what}", [one["heard"] for one in those], [of] * 5)
        time.sleep(65)  # longer than a quiet socket may stay
        is_so("how many are there after a minute", pages.ask(None, "open"), CROWD)
        if among[DATA] > DATA_MIB:
            raise RuntimeError(f"{DATA} holds {among[DATA]} MiB")
        pages.ask(None, "leave")
        time.sleep(3)
        return {
            "of": CROWD, "all_in_ms": joined["last_ms"],
            "kib_each": {program: round((among[program] - before[program]) * 1024 / CROWD, 1) for program in among},
            "mib_before_with_after": {program: [before[program], among[program], holds(program)] for program in among},
            "a_message_to_all_ms": statistics.median(one["last_ms"] for one in words),
            "a_row_to_all_ms": statistics.median(one["last_ms"] for one in told), "a_read_alone": alone, "a_read_beside_them": beside,
        }

    step(f"{CROWD} pages are open and quiet: each hears every message and every row", many)

    def ends():
        """Off is off at once, and on again it is as it was."""
        pages.begin("ada")
        pages.joins("ada", "hall")
        began = time.time() * 1000
        app.switches(realtime=False)
        ended = pages.ends("ada", "hall") - began
        is_so("a new socket", app.opens(), 404)
        app.switches(realtime=True)
        drive.wait("the first socket", lambda: app.opens() == 101, 60, 0.5)
        return {"ended_ms": round(ended)}

    step("switched off it ends for everybody, and switched on again it opens", ends)
    step("no service broke off, and the kernel has ended nothing", healthy)
    pages.closes()
    with open(state_path, "w") as f:
        json.dump(state, f)


def after(state_path, out_path):
    state = json.load(open(state_path))
    if "people" not in state.get("realtime", {}):
        return True  # the steps before have said why
    app, private = App(state), guide()["js"][1]
    pages = Pages(f"https://{app.host}", app.its["ref"])

    def back():
        drive.wait("the first socket", lambda: quietly(app.opens) == 101, 180, 1)
        pages.begin("ada", "bob")
        for who, (email, password) in app.its["people"].items():
            asks = {"email": email, "password": password}
            drive.wait(f"{who} signs in", lambda: not pages.ask(who, "auth", "signInWithPassword", asks)["error"], 60, 2)
        pages.joins("bob", "room-1", code=private, changes=ALL_CHANGES)
        row = pages.writes("ada", "after the restart")["data"]
        pages.hears("bob", "change", event="INSERT", row=row)
        is_so("what the trigger tells", pages.hears("bob", "message", event="INSERT")["payload"]["record"], row)

    def gone():
        database, its_ref = f"/v1/databases/{app.its['database']}", app.database()["ref"]
        apps.confirmed(app.me, lambda: app.me.call("DELETE", database, {"confirm_name": its_ref}))
        pages.ends("bob", "room-1", 60)
        apps.remove(app.me, app.its)
        drive.wait("nobody answers there", lambda: quietly(app.opens) != 101, 60, 1)

    ok = apps.step(out_path, "after a restart of the machine rows and messages are told again", back)
    ok &= apps.step(out_path, "nothing went wrong in the services meanwhile", healthy)
    ok &= apps.step(out_path, "the project is deleted, and its channels end", gone)
    pages.closes()
    return not ok


if __name__ == "__main__":
    apps.names_lead_to_the_edge()
    sys.exit(1 if {"run": run, "after": after}[sys.argv[1]](*sys.argv[2:]) else 0)
