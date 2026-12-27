#!/usr/bin/env python3
"""The runner's side of commands.sh: a person at a terminal, an agent with a token, the owner who approves, and whoever
is told of alerts.

    commands.py setup STATE.json OUT.jsonl      a project with the services `web` (has a shell) and `bare` (has none), on
                                                production and on `development`, and a token for commands
    commands.py run STATE.json OUT.jsonl        `oxa exec` and `oxa mcp`, on both; a terminal that stays open meanwhile
    commands.py nextcloud STATE.json OUT.jsonl  the password of its admin, set with a command: by the owner and by `oxa`
    commands.py consoles STATE.json OUT.jsonl   the same over two processes of the console
    commands.py alerts STATE.json OUT.jsonl     a service that crashes, and its repair: told once each, signed
    commands.py traces STATE.json OUT.jsonl     what was typed, and the values of variables, stand nowhere on the server

env: as tests/one-server/drive.py, and EDGE, OXA (the program), APP_GOOD, APP_BROKEN, APP_BARE (images as the machine
pulls them), QUIET_TERMINAL_SECONDS. STATE.json holds the run's secrets and stays on the runner.
"""
import base64
import contextlib
import fcntl
import hashlib
import hmac
import json
import os
import pty
import re
import secrets
import select
import shlex
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import upgrade  # noqa: E402 - the owner's session, and how a step is written down
from upgrade import Wrong, apps, drive, load, save, speed, told  # noqa: E402

HOME = tempfile.mkdtemp()  # oxa finds no settings of somebody else
PACE_S = 2.1  # 30 commands and streams a minute are a workspace's limit
SERVICES = '[services.web]\nkind = "web"\nport = 8080\n\n[services.bare]\nkind = "web"\nport = 8080\n'
last_start = [0.0]


def deploy(me, environment, images, config):
    made = me.call("POST", f"/v1/environments/{environment}/deployments",
                   {"source": {"type": "images", "images": images, "config": config, "migrations": []}})
    return apps.deployed(me, made["id"])


def setup(state_path, out):
    state = load(state_path)
    upgrade.session(state_path)
    state = load(state_path)
    me = upgrade.owner(state)

    def tools():
        project = me.call("POST", f"/v1/workspaces/{state['workspace']}/projects", {"name": "Tools"})
        production = next(e for e in me.call("GET", f"/v1/projects/{project['id']}/environments")["data"] if e["kind"] == "production")
        development = me.call("POST", f"/v1/projects/{project['id']}/environments", {"name": "development"})
        both = {"production": production, "development": development}
        if development["kind"] == "production":
            raise RuntimeError("the second environment is a production too")
        found = {"project": project["id"]}
        for name, environment in both.items():
            deploy(me, environment["id"], {"web": os.environ["APP_GOOD"], "bare": os.environ["APP_BARE"]}, SERVICES)
            services = me.call("GET", f"/v1/environments/{environment['id']}/services")["data"]
            found[name] = {"environment": environment["id"], **{s["service_name"]: s["service_id"] for s in services}}
        scopes = ["projects:read", "deployments:read", "approvals:read", "services:exec"]
        token = me.call("POST", f"/v1/workspaces/{state['workspace']}/tokens", {"name": "commands", "scopes": scopes, "expires_in_days": 1})
        state.update(tools=found, token=token["token"], words={k: f"{k}-{secrets.token_hex(12)}" for k in ("variable", "input", "typed")})
        save(state, state_path)

    if not told(out, "a project with a second environment, and a token for commands", tools):
        sys.exit(1)


# ---------------------------------------------------------------- oxa


def pace():
    time.sleep(max(0, last_start[0] + PACE_S - time.monotonic()))
    last_start[0] = time.monotonic()


def called(state, words, env):
    known = {"PATH": os.environ["PATH"], "HOME": HOME, "OXA_TOKEN": state["token"], "OXA_API_URL": drive.CONSOLE,
             "OXA_CA_FILE": os.environ["CA"], "NO_COLOR": "1", "TERM": "xterm-256color"}
    return [os.environ["OXA"], *words], {**known, **(env or {})}


def oxa(state, place, *words, stdin=None, env=None, timeout=180):
    """`oxa exec …` on production or development, without a terminal: how it ended, and what it printed."""
    pace()
    line, known = called(state, ["--project", state["tools"]["project"], "--env", place, "exec", *words], env)
    how = {"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}
    done = subprocess.run(line, capture_output=True, timeout=timeout, env=known, **how)
    done.said = done.stderr.decode(errors="replace").strip()
    return done


def expect(done, code, stdout=None, says=None):
    if done.returncode != code or (stdout is not None and done.stdout != stdout) or (says and says not in done.said):
        raise RuntimeError(f"exit {done.returncode} and not {code}: {done.stdout[-300:]!r} {done.said[-400:]!r}")


class Terminal:
    """A program at a terminal of its own, as somebody has it on the screen."""

    def __init__(self, state, words, rows=40, cols=120, env=None):
        pace()
        line, known = called(state, words, env)
        self.master, slave = pty.openpty()
        self.size(rows, cols)
        self.process = subprocess.Popen(line, stdin=slave, stdout=slave, stderr=slave, env=known, start_new_session=True,
                                        preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0))
        os.close(slave)
        self.text = ""

    def size(self, rows, cols):
        fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def type(self, text):
        os.write(self.master, text.encode())

    def reads(self, seconds):
        """What came within the time; None when the other side is gone."""
        if not select.select([self.master], [], [], max(0, seconds))[0]:
            return ""
        try:
            piece = os.read(self.master, 65536)
        except OSError:
            return None
        self.text += piece.decode(errors="replace")
        return piece

    def sees(self, pattern, seconds=20):
        until = time.monotonic() + seconds
        while not (found := re.search(pattern, self.text)):
            if time.monotonic() > until or self.reads(until - time.monotonic()) is None:
                raise RuntimeError(f"the terminal does not show {pattern!r}: {self.text[-400:]!r}")
        self.text = self.text[found.end():]
        return found

    def ends(self, seconds=20):
        until = time.monotonic() + seconds
        while self.process.poll() is None and time.monotonic() < until:
            self.reads(0.2)
        while self.reads(0):
            pass
        if self.process.poll() is None:
            self.process.kill()
            raise RuntimeError(f"still open after {seconds} s: {self.text[-400:]!r}")
        return self.process.returncode


def terminal(state, *words, **more):
    return Terminal(state, ["--project", state["tools"]["project"], "--env", "development", "exec", *words], **more)


def shell(state, **more):
    """A shell in `web` that has answered."""
    t = terminal(state, "web", **more)
    t.type("echo here-$((40 + 2))\n")
    t.sees("here-42", 40)
    return t


def exec_path(state, place, service="web"):
    at = state["tools"][place]
    return f"/v1/environments/{at['environment']}/services/{at[service]}/commands"


def by_owner(me, state, place, words, **more):
    pace()
    return me.call("POST", exec_path(state, place), {"command": words, **more})


def approve(me, id):
    return me.call("POST", f"/v1/approvals/{id}/approve", {})


def lines_in(me, state, file):
    done = by_owner(me, state, "production", ["sh", "-c", f"cat {file} 2>/dev/null | wc -l"])
    if done["exit_code"] != 0:
        raise RuntimeError(f"{file} was not looked at: {done['state']} {done['problem']}")
    return int(done["stdout"])


CONSOLE_MEMORY = 'grep ^RssAnon "/proc/$(systemctl show -p MainPID --value oxarium-backend)/status"'


def console_memory():
    return int(drive.on_machine("sh", "-c", CONSOLE_MEMORY).split()[1]) / 1024


@contextlib.contextmanager
def watched_memory(facts):
    """What the console holds of its own (MiB): before, the most meanwhile, and ten seconds later."""
    over, seen = threading.Event(), [console_memory()]
    facts["console_mib"] = [round(seen[0], 1)]

    def look():
        while not over.wait(0.5):
            seen.append(console_memory())

    watcher = threading.Thread(target=look)
    watcher.start()
    try:
        yield
    finally:
        over.set()
        watcher.join()
        time.sleep(10)
        facts["console_mib"] += [round(max(seen), 1), round(console_memory(), 1)]


# ---------------------------------------------------------------- on development: streams


def streams(state, out):
    words = state["words"]
    told(out, "`oxa exec -- sh -c 'exit 3'` ends with 3", lambda: expect(oxa(state, "development", "web", "--", "sh", "-c", "exit 3"), 3, b""))

    def apart():
        said = 'echo "$GREETING"; echo "$FROM_HERE" >&2; test -n "$PASS"'
        done = oxa(state, "development", "web", "-e", "GREETING=good day", "-e", "FROM_HERE", "-e", "PASS", "--", "sh", "-c", said,
                   env={"FROM_HERE": "from here", "PASS": words["variable"]})
        expect(done, 0, b"good day\n", "from here")

    told(out, "what it prints and what it complains of stay apart, and it has the variables", apart)

    def missing():
        expect(oxa(state, "development", "web", "--", "no-such-program"), 127, says="no-such-program")
        expect(oxa(state, "development", "bare", "--", "ls"), 127, says="ls")
        t = terminal(state, "bare")
        code = t.ends(40)
        if code != 127 or "no shell" not in t.text:
            raise RuntimeError(f"a terminal in an image without a shell: {code} {t.text[-300:]!r}")
        return {"without_a_shell": " ".join(t.text.split())}

    told(out, "a program that is not there, and an image without a shell, get their sentence", missing)

    def late():
        began = time.monotonic()
        expect(oxa(state, "development", "web", "--timeout", "3s", "--", "sleep", "60"), 124)
        return {"after_s": round(time.monotonic() - began, 1)}

    told(out, "a command that takes too long is stopped", late)

    def much():
        facts, data = {}, os.urandom(100_000_000)
        with watched_memory(facts):
            began = time.monotonic()
            done = oxa(state, "development", "web", "-i", "--", "cat", stdin=data, timeout=300)
            facts["seconds"] = round(time.monotonic() - began, 1)
        same = hashlib.sha256(done.stdout).digest() == hashlib.sha256(data).digest()
        facts["bytes"] = len(done.stdout)
        if done.returncode != 0 or not same or facts["console_mib"][2] > facts["console_mib"][0] + 8:
            raise Wrong({**facts, "exit": done.returncode, "whole": same, "said": done.said[-300:]})
        return facts

    told(out, "100 MB through `oxa exec -i -- cat` come back whole, and the console's memory stays where it was", much)

    def as_json():
        done = oxa(state, "development", "web", "--json", "--", "sh", "-c", "echo out; echo err >&2; exit 4")
        expect(done, 4)
        said = json.loads(done.stdout)
        if (said["state"], said["exit_code"], said["stdout"], said["stderr"], said["truncated"]) != ("ended", 4, "out\n", "err\n", False):
            raise RuntimeError(done.stdout.decode()[:600])

    told(out, "`--json` has one object with all of it", as_json)

    def screen():
        t = shell(state)
        try:
            # A shell that can edit its line goes back to the line's start with \r before a program prints.
            t.type("stty size\n")
            t.sees(r"[\r\n]40 120\r?\n")
            t.size(30, 100)
            until = time.monotonic() + 10
            while True:
                t.type("stty size\n")
                if t.sees(r"[\r\n](\d+ \d+)\r?\n")[1] == "30 100":
                    break
                if time.monotonic() > until:
                    raise RuntimeError("the new size of the window does not arrive")
                time.sleep(0.5)
            t.type("sleep 1000\n")
            time.sleep(2)
            t.type("\x03")
            t.type("echo rc=$?\n")
            t.sees(r"[\r\n]rc=130", 10)
            t.type(f": {words['typed']}\n")
            t.type("exit 5\n")
            if (code := t.ends()) != 5:
                raise RuntimeError(f"exit 5 in the shell ends oxa with {code}")
        finally:
            t.process.kill()  # a terminal that stays open counts for the next steps

    told(out, "a terminal has the window's size, also a new one; Ctrl-C stops what runs in it; its exit code is oxa's", screen)

    def script():
        pace()
        line, known = called(state, ["--project", state["tools"]["project"], "--env", "development", "exec", "web", "--", "sh", "-c", "tty && exit 7"], None)
        done = subprocess.run(["script", "-qec", shlex.join(line), "/dev/null"], stdin=subprocess.DEVNULL, capture_output=True, timeout=60, env=known)
        if done.returncode != 7 or b"/dev/pts/" not in done.stdout:
            raise RuntimeError(f"exit {done.returncode}: {done.stdout[-300:]!r}")

    told(out, "the same under `script`: the command has a terminal", script)


def fifth(state, out):
    def look():
        open_ones = [shell(state) for _ in range(3)]  # and the quiet one
        try:
            done = oxa(state, "development", "web", "--", "true")
            if done.returncode == 0:
                raise RuntimeError("a fifth stream of one token was let in")
            return {"exit": done.returncode, "says": done.said[-300:]}
        finally:
            for t in open_ones:
                t.type("exit 0\n")
                t.ends()

    told(out, "a fifth stream of one token is refused, with a sentence", look)


# ---------------------------------------------------------------- on production: a person reads first


def held(state, *words, **more):
    done = oxa(state, "production", *words[:1], "--json", "--no-wait", *words[1:], **more)
    if done.returncode != 10:
        raise RuntimeError(f"exit {done.returncode} and not 10: {done.stdout[-300:]!r} {done.said[-300:]!r}")
    return json.loads(done.stdout)


def approvals(state, me, out):
    words = state["words"]

    def refused():
        t = Terminal(state, ["--project", state["tools"]["project"], "--env", "production", "exec", "web"])
        if (code := t.ends()) != 2 or "no terminal on production" not in " ".join(t.text.split()):
            raise RuntimeError(f"{code} {t.text[-300:]!r}")
        done = oxa(state, "production", "web", "--no-wait", "--", "true")
        expect(done, 10)
        if b"approval id" not in done.stdout:
            raise RuntimeError(f"no approval is named: {done.stdout[-300:]!r}")

    told(out, "on production a token gets no terminal, and a command waits for a person (exit 10)", refused)

    def once():
        file = f"/tmp/ran-{secrets.token_hex(4)}"
        command = ["sh", "-c", f'echo ran >> {file}; test -n "$PASS" && cat | sha256sum && wc -l < {file}']
        text = (words["input"] + base64.b64encode(os.urandom(48 << 10)).decode())[: 64 << 10]
        same = {"stdin": text.encode(), "env": {"PASS": words["variable"]}}
        approval = held(state, "web", "-i", "-e", "PASS", "--", *command, **same)
        shown = me.call("GET", f"/v1/approvals/{approval['id']}")["resource"]["exec"]
        if (shown["command"], shown["env"], shown["stdin_bytes"], shown["timeout_s"]) != (command, ["PASS"], len(text), 60):
            raise RuntimeError(f"the owner reads something else: {json.dumps(shown)[:500]}")
        status = refusal(state, approval["id"])
        if lines_in(me, state, file) != 0:
            raise RuntimeError("it ran before somebody had approved it")
        approve(me, approval["id"])
        if lines_in(me, state, file) != 0:
            raise RuntimeError("it ran as it was approved, and not as it was called again")
        other = oxa(state, "production", "web", "-i", "-e", "PASS", "--approval", approval["id"], "--", "sh", "-c", "echo another", **same)
        if other.returncode == 0:
            raise RuntimeError("the approval was good for another command")
        run = ["web", "-i", "-e", "PASS", "--approval", approval["id"], "--", *command]
        expect(oxa(state, "production", *run, **same), 0, f"{hashlib.sha256(text.encode()).hexdigest()}  -\n1\n".encode())
        again = oxa(state, "production", *run, **same)
        if again.returncode == 0 or lines_in(me, state, file) != 1:
            raise RuntimeError(f"it ran a second time: exit {again.returncode}")
        return {"input_bytes": len(text), "the_token_cannot_approve": status, "another_command": other.said[-200:], "a_second_time": again.said[-200:]}

    told(out, "a command that was approved has 64 KiB of input whole, runs exactly once, and no other one does", once)

    def tail():
        command = ["sh", "-c", "head -c 100000000 /dev/zero | tr '\\0' x; echo end"]
        approval = held(state, "web", "--", *command)
        approve(me, approval["id"])
        done = oxa(state, "production", "web", "--json", "--approval", approval["id"], "--", *command)
        expect(done, 0)
        said = json.loads(done.stdout)
        if len(said["stdout"]) != 64 << 10 or not said["stdout"].endswith("xend\n") or not said["truncated"]:
            raise RuntimeError(f"{len(said['stdout'])} characters, truncated {said['truncated']}")
        return {"kept_of_100_mb": len(said["stdout"])}

    told(out, "of 100 MB that a command on production prints the last 64 KiB are kept, and it says so", tail)

    def waits():
        found = {}

        def owner():
            for _ in range(60):
                for a in me.call("GET", f"/v1/workspaces/{state['workspace']}/approvals?status=pending")["data"]:
                    a = me.call("GET", f"/v1/approvals/{a['id']}")  # only there is the command
                    if (a["resource"].get("exec") or {}).get("command") == ["echo", "waited"]:
                        found["approved"] = approve(me, a["id"])["status"]
                        return
                time.sleep(1)

        person = threading.Thread(target=owner)
        person.start()
        done = oxa(state, "production", "web", "--wait", "--", "echo", "waited")
        person.join()
        expect(done, 0, b"waited\n")
        return found

    told(out, "`--wait` waits for the person and runs it then", waits)


def refusal(state, id):
    """The token's own try to approve what it has asked for."""
    try:
        drive.Client(token=state["token"]).call("POST", f"/v1/approvals/{id}/approve", {})
    except RuntimeError as error:
        found = re.search(r": (4\d\d) ", f"{error}")
        if found:
            return int(found[1])
        raise
    raise RuntimeError("a token has approved its own command")


class Tool:
    """An agent that has started `oxa mcp`: one message a line."""

    def __init__(self, state):
        line, known = called(state, ["mcp"], None)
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

    def exec(self, **arguments):
        pace()
        said = self.ask("tools/call", {"name": "services_exec", "arguments": arguments})
        value = said.get("structuredContent") or json.loads(said["content"][0]["text"])
        if said.get("isError"):
            raise RuntimeError(f"services_exec: {json.dumps(value)[:400]}")
        return value


def agent(state, me, out):
    project = {"project": state["tools"]["project"]}

    def look():
        tool = Tool(state)
        try:
            if "services_exec" not in [t["name"] for t in tool.ask("tools/list", {})["tools"]]:
                raise RuntimeError("the tool is not offered")
            here = tool.exec(service="web", environment="development", command=["sh", "-c", "echo tool; exit 6"], **project)
            if (here["status"], here["exit_code"], here["stdout"]) != ("ended", 6, "tool\n"):
                raise RuntimeError(json.dumps(here)[:400])
            long = tool.exec(service="web", environment="development", command=["sh", "-c", "sleep 8; echo late"], wait_seconds=1, **project)
            if long["status"] not in ("waiting", "running"):
                raise RuntimeError(f"a command of 8 s is over after one: {json.dumps(long)[:300]}")
            read = tool.exec(service="web", environment="development", command_id=long["command_id"], wait_seconds=30, **project)
            if (read["status"], read["stdout"]) != ("ended", "late\n"):
                raise RuntimeError(json.dumps(read)[:400])
            there = {"service": "web", "environment": "production", "command": ["echo", "approved"], "reason": "the gate", **project}
            asked = tool.exec(**there)
            if asked["status"] != "held_for_approval":
                raise RuntimeError(json.dumps(asked)[:400])
            approve(me, asked["approval_id"])
            ran = tool.exec(**there, approval_id=asked["approval_id"])
            if (ran["status"], ran["exit_code"], ran["stdout"]) != ("ended", 0, "approved\n"):
                raise RuntimeError(json.dumps(ran)[:400])
        finally:
            tool.process.stdin.close()
            tool.process.wait(timeout=20)

    told(out, "an agent's tool `services_exec`: a command, one that it comes back for, and one that waits for a person", look)


def over_a_restart(state, me, out):
    def look():
        file = f"/tmp/once-{secrets.token_hex(4)}"
        command = ["sh", "-c", f"echo ran >> {file}; sleep 15; wc -l < {file}"]
        approval = held(state, "web", "--", *command)
        drive.on_machine("systemctl", "restart", "oxarium-node", timeout=90)
        approve(me, approval["id"])
        found = {}

        def restart():
            time.sleep(6)
            began = time.monotonic()
            drive.on_machine("systemctl", "restart", "oxarium-node", timeout=90)
            found["the_agent_was_away_s"] = round(time.monotonic() - began, 1)

        other = threading.Thread(target=restart)
        other.start()
        done = oxa(state, "production", "web", "--approval", approval["id"], "--", *command)
        other.join()
        expect(done, 0, b"1\n")
        if (n := lines_in(me, state, file)) != 1:
            raise RuntimeError(f"it ran {n} times")
        return {**found, "said": done.said[-200:]}

    told(out, "an approved command runs exactly once, also when the server's agent is restarted in between", look)


def commands(state_path, out):
    state = load(state_path)
    me, quiet, began = upgrade.owner(state), None, time.monotonic()
    try:
        quiet = shell(state)
    except Exception as error:  # noqa: BLE001 - the steps below say it once more, each for itself
        print(f"no terminal: {error}", flush=True)
    streams(state, out)
    if quiet:
        fifth(state, out)
    approvals(state, me, out)
    agent(state, me, out)

    def still():
        if not quiet:
            raise RuntimeError("it was never open")
        time.sleep(max(0, began + float(os.environ.get("QUIET_TERMINAL_SECONDS") or 600) - time.monotonic()))
        minutes = round((time.monotonic() - began) / 60, 1)
        quiet.type("echo still-$((40 + 2))\n")
        quiet.sees("still-42")
        images = {"web": os.environ["APP_GOOD"], "bare": os.environ["APP_BARE"]}
        deploy(me, state["tools"]["development"]["environment"], images, SERVICES)
        code = quiet.ends(60)
        said = " ".join(quiet.text.split())
        if code != 1 or "container ended" not in said:
            raise RuntimeError(f"{code} {said[-300:]!r}")
        return {"quiet_minutes": minutes, "says": said[-200:]}

    told(out, "a terminal stays open while nobody types, and ends with its container", still)
    over_a_restart(state, me, out)


# ---------------------------------------------------------------- Nextcloud


def nextcloud(state_path, out):
    state = load(state_path)
    me, made, facts = upgrade.owner(state), [], {}

    def install():
        app = me.call("GET", "/v1/apps/nextcloud")
        return apps.install(me, state["workspace"], {"slug": "nextcloud", "values": apps.questions(app)}, "Nextcloud", made)

    drive.wait("the catalogue", lambda: any(a["slug"] == "nextcloud" for a in me.call("GET", "/v1/apps")["data"]), seconds=300)
    if not told(out, "Nextcloud from the store", install):
        return
    project = made[0]
    environment = me.call("GET", f"/v1/projects/{project['id']}/environments")["data"][0]
    service = next(s for s in me.call("GET", f"/v1/environments/{environment['id']}/services")["data"] if s["service_name"] == "nextcloud")
    app = {"environment": environment["id"], "service": service["service_id"]}
    url = apps.address(me, project)

    def lets_in(password):
        request = urllib.request.Request(urllib.parse.urljoin(url, "/ocs/v1.php/cloud/user?format=json"), headers={
            "Authorization": "Basic " + base64.b64encode(f"{facts['user']}:{password}".encode()).decode(),
            "OCS-APIRequest": "true", "User-Agent": drive.BROWSER})
        try:
            with urllib.request.build_opener(urllib.request.HTTPSHandler(context=drive.tls())).open(request, timeout=60) as answer:
                return json.loads(answer.read())["ocs"]["data"]["id"] == facts["user"]
        except urllib.error.HTTPError as error:
            if error.code == 401:
                return False
            raise

    def reset(user):
        return ["su", "-p", "www-data", "-s", "/bin/sh", "-c", f"php /var/www/html/occ user:resetpassword --password-from-env {user}"]

    def by_the_owner():
        facts["user"] = upgrade.command(me, app, ["sh", "-c", 'printf %s "$NEXTCLOUD_ADMIN_USER"'])
        password = secrets.token_urlsafe(18)
        state["words"]["nextcloud"] = password
        save(state, state_path)
        upgrade.command(me, app, reset(facts["user"]), env={"OC_PASS": password})
        if not lets_in(password):
            raise RuntimeError("Nextcloud does not take the new password")

    told(out, "the password of Nextcloud's admin is set with `occ` from the console", by_the_owner)

    def by_oxa():
        password = secrets.token_urlsafe(18)
        state["words"]["nextcloud_by_oxa"] = password
        save(state, state_path)
        elsewhere = {**state, "tools": {**state["tools"], "project": project["id"]}}
        words = ["nextcloud", "-e", "OC_PASS", "--", *reset(facts["user"])]
        approval = held(elsewhere, *words, env={"OC_PASS": password})
        approve(me, approval["id"])
        done = oxa(elsewhere, "production", words[0], "--approval", approval["id"], *words[1:], env={"OC_PASS": password})
        expect(done, 0)
        if not lets_in(password):
            raise RuntimeError("Nextcloud does not take the new password")

    told(out, "the same with `oxa exec`, after the owner's approval", by_oxa)


# ---------------------------------------------------------------- two processes of the console


def consoles(state_path, out):
    state = load(state_path)

    def look():
        took = []
        for _ in range(12):
            began = time.monotonic()
            expect(oxa(state, "development", "web", "--", "sh", "-c", "echo there; exit 3"), 3, b"there\n")
            took.append(round(time.monotonic() - began, 2))
        log = drive.on_machine("journalctl", "--no-pager", "-o", "cat", "-u", "one-server-second", timeout=60).splitlines()
        streams_there = [line for line in log if "/agent/v1/streams/" in line and "request completed" in line]
        turned_away = sum(bool(re.search(r'"?status"?[:=] ?409', line)) for line in streams_there)
        facts = {"streams": len(took), "went_to_the_other_first": turned_away, "seconds": sorted(took)}
        if not turned_away or max(took) > 8:
            raise Wrong({**facts, "of_the_other": [line[-300:] for line in streams_there[:2]]})
        return facts

    told(out, "a stream finds the process that has the person, also when the agent gets the other one first", look)

    def rest():
        done = []
        for _ in range(4):
            began = time.monotonic()
            answer = oxa(state, "development", "web", "--json", "--", "sh", "-c", "sleep 1; echo told")
            expect(answer, 0)
            done.append(round(time.monotonic() - began, 2))
        data = os.urandom(20_000_000)
        back = oxa(state, "development", "web", "-i", "--", "cat", stdin=data)
        if back.stdout != data:
            raise RuntimeError(f"{len(back.stdout)} of {len(data)} bytes came back: {back.said[-300:]}")
        t = shell(state)
        t.type("exit 5\n")
        if (code := t.ends()) != 5:
            raise RuntimeError(f"a terminal ends with {code}")
        return {"a_command_of_1_s_takes_s": sorted(done)}

    told(out, "a command with an answer, 20 MB and a terminal over two processes of the console", rest)


# ---------------------------------------------------------------- alerts

HOOK = "/root/one-server/hook.jsonl"


def heard(secret):
    """What came to the webhook, each looked at as its page says: signed by the channel's secret, and not old."""
    key, out = base64.b64decode(secret.removeprefix("whsec_")), []
    for line in drive.on_machine("sh", "-c", f"cat {HOOK} 2>/dev/null || true", timeout=60).splitlines():
        one = json.loads(line)
        h = one["headers"]
        signed = f"{h['webhook-id']}.{h['webhook-timestamp']}.{one['body']}".encode()
        mine = "v1," + base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode()
        body = json.loads(one["body"])
        body["signed"] = any(hmac.compare_digest(mine, said) for said in h["webhook-signature"].split())
        body["late_s"] = round(one["at"] - int(h["webhook-timestamp"]))
        out.append(body)
    return out


def alerts(state_path, out):
    state = load(state_path)
    me, made = upgrade.owner(state), {}
    config = '[services.web]\nkind = "web"\nport = 8080\n'

    def ready():
        project = me.call("POST", f"/v1/workspaces/{state['workspace']}/projects", {"name": "Alerts"})
        environment = me.call("GET", f"/v1/projects/{project['id']}/environments")["data"][0]
        channel = me.call("POST", f"/v1/workspaces/{state['workspace']}/alert-channels",
                          {"type": "webhook", "name": "The machine", "url": "http://127.0.0.1:9999/alerts", "rules": None, "project_ids": [project["id"]]})
        made.update(environment=environment["id"], secret=channel["secret"])
        me.call("POST", f"/v1/alert-channels/{channel['id']}/test", {})
        said = drive.wait("the test message", lambda: heard(made["secret"]), seconds=60)
        if [(m["type"], m["signed"]) for m in said] != [("test", True)]:
            raise RuntimeError(json.dumps(said)[:600])
        deploy(me, made["environment"], {"web": os.environ["APP_GOOD"]}, config)

    if not told(out, "a webhook gets a signed message to try it", ready):
        return

    def of(kind):
        return [m for m in heard(made["secret"]) if m["type"] == kind and m["alert"]["rule"] == "crash_loop"]

    def look():
        began = time.monotonic()
        deploy(me, made["environment"], {"web": os.environ["APP_BROKEN"]}, config)
        drive.wait("the message that it crashes", lambda: of("alert.firing"), seconds=900, every=10)
        facts = {"firing_after_s": round(time.monotonic() - began)}
        began = time.monotonic()
        deploy(me, made["environment"], {"web": os.environ["APP_GOOD"]}, config)
        drive.wait("the message that it runs again", lambda: of("alert.resolved"), seconds=1500, every=10)
        facts["resolved_after_s"] = round(time.monotonic() - began)
        time.sleep(150)  # two more minutes of the pass that looks for them
        firing, resolved = of("alert.firing"), of("alert.resolved")
        everything = heard(made["secret"])
        facts |= {"firing": len(firing), "resolved": len(resolved), "says": firing[0]["text"][:300], "and_then": resolved[0]["text"][:300],
                  "other_messages": [f"{m['type']} {(m.get('alert') or {}).get('rule')}" for m in everything if m not in firing + resolved][1:]}
        right = len(firing) == len(resolved) == 1 and firing[0]["alert"]["id"] == resolved[0]["alert"]["id"]
        if not right or not all(m["signed"] for m in everything):
            raise Wrong({**facts, "signed": [m["signed"] for m in everything]})
        return facts

    told(out, "a service that crashes is told once, and its repair once, both signed", look)


# ---------------------------------------------------------------- what is left of it on the server

LOOK_FOR = """word=$(cat <<'WORD'
%s
WORD
)
echo "journal $(journalctl --no-pager -o cat | grep -cF -- "$word")"
grep -rlsF -- "$word" /var/log /var/lib/oxarium-node /var/lib/oxarium /run /tmp /var/tmp /etc/oxarium /etc/oxarium-node | sed 's/^/file /'
echo "database $(runuser -u postgres -- pg_dump -d oxarium | grep -cF -- "$word")"
true
"""


def traces(state_path, out):
    state = load(state_path)
    me, words = upgrade.owner(state), state["words"]

    def nowhere():
        found = {}
        looked_for = {**words, "input_as_the_agent_gets_it": base64.b64encode(words["input"].encode()).decode()[:24]}
        for name, word in looked_for.items():
            said = speed.machine(LOOK_FOR % word).stdout.split("\n")
            left = [line for line in said if line and not line.endswith(" 0")]
            if left or len(said) < 2:
                found[name] = left or said
        if found:
            raise Wrong({"found": found})
        return {"looked_for": len(looked_for)}

    told(out, "what was typed and the values of variables are in no log, no file and no entry of the database", nowhere)

    def written():
        seen = {}
        for action in ("service.exec", "service.exec_ended", "service.terminal_opened", "service.terminal_closed"):
            seen[action.removeprefix("service.")] = len(me.call("GET", f"/v1/workspaces/{state['workspace']}/audit?action={action}&limit=100")["data"])
        if not all(seen.values()):
            raise Wrong(seen)
        return seen

    told(out, "the audit log has who asked for what, and how it ended", written)


COMMANDS = {"setup": setup, "run": commands, "nextcloud": nextcloud, "consoles": consoles, "alerts": alerts, "traces": traces}

if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] not in COMMANDS:
        sys.exit(__doc__)
    apps.names_lead_to_the_edge()
    COMMANDS[sys.argv[1]](*sys.argv[2:])
