#!/usr/bin/env python3
"""Signs in to an app the way a person does, and looks whether anything opens without it.

    python3 -I signin.py <slug> <address> <user> <password> [--again]

It leaves a little test data in the app; with --again it looks for that data (after a restart or an update).
Exit 0: all right. For an app that has a password only, give "" as the user. INSECURE=1 skips the check of the certificate.
"""
import base64, hashlib, http.client, io, json, os, socket, ssl, sys, tarfile, time, urllib.parse

again, bad = False, []
FORM = {"Content-Type": "application/x-www-form-urlencoded"}


def connect(timeout=60):
    u = urllib.parse.urlsplit(BASE)
    if u.scheme == "http":
        return http.client.HTTPConnection(u.hostname, u.port or 80, timeout=timeout)
    trust = ssl._create_unverified_context() if os.environ.get("INSECURE") else None
    return http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=timeout, context=trust)


def origin():
    """The address as a browser writes it into `Origin`: without the usual port."""
    u = urllib.parse.urlsplit(BASE)
    usual = u.port in (None, 443 if u.scheme == "https" else 80)
    return f"{u.scheme}://{u.hostname}" + ("" if usual else f":{u.port}")


def ask(method, path, body=None, headers=None, auth=None, timeout=60, raw=False):
    h = dict(headers or {})
    if auth:
        h["Authorization"] = "Basic " + base64.b64encode(":".join(auth).encode()).decode()
    if isinstance(body, (dict, list)):
        body = json.dumps(body)
        h.setdefault("Content-Type", "application/json")
    if method != "GET":
        h.setdefault("Origin", origin())  # as a browser does
    c = connect(timeout)
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    data = r.read()
    print(" ", method, path[:80], "->", r.status, flush=True)
    return (r.status, data.decode("utf-8", "replace"), r) if raw else (r.status, data.decode("utf-8", "replace"))


def status(method, path, **how):
    return ask(method, path, **how)[0]


def live(path, headers=None, auth=None):
    """The answer to a WebSocket handshake: 101 when it opens."""
    u = urllib.parse.urlsplit(BASE)
    s = socket.create_connection((u.hostname, u.port or (443 if u.scheme == "https" else 80)), 30)
    if u.scheme == "https":
        trust = ssl._create_unverified_context() if os.environ.get("INSECURE") else ssl.create_default_context()
        s = trust.wrap_socket(s, server_hostname=u.hostname)
    h = {"Host": origin().split("//")[1], "Origin": origin(), "Connection": "Upgrade", "Upgrade": "websocket", "Sec-WebSocket-Version": "13", "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ=="}
    h |= headers or {}
    if auth:
        h["Authorization"] = "Basic " + base64.b64encode(":".join(auth).encode()).decode()
    s.sendall((f"GET {path} HTTP/1.1\r\n" + "".join(f"{n}: {v}\r\n" for n, v in h.items()) + "\r\n").encode())
    answer = s.recv(200).decode("utf-8", "replace")
    s.close()
    print("  WebSocket", path[:80], "->", answer.split("\r\n")[0], flush=True)
    return int((answer.split() + ["0", "0"])[1])


def wait(path="/", seconds=300, ok=lambda s: s < 500):
    end = time.time() + seconds
    while True:
        try:
            s, b = ask("GET", path)
            if ok(s):
                return b
        except OSError as e:
            print("  waits:", e, flush=True)
        if time.time() > end:
            sys.exit(f"BAD  {path} did not answer")
        time.sleep(2)


def check(what, true, got=""):
    if not true:
        bad.append(what)
    print("OK  " if true else "BAD ", what, "" if true else str(got)[:600], flush=True)


def closed(*paths):
    for path in paths:
        s, b = ask("GET", path)
        check("closed without a sign-in: " + path, s in (401, 403), (s, b))


def form(**fields):
    return urllib.parse.urlencode(fields)


def bearer(token):
    return {"Authorization": "Bearer " + token}
# --- one function per app: `me` is (user, password)


def gotify(me):
    wait("/version")
    closed("/application", "/client", "/user")
    check("wrong password", status("GET", "/application", auth=(me[0], "admin")) == 401)
    check("nobody else can register", status("POST", "/user", body={"name": "x", "pass": "xxxxxxxx", "admin": False}) in (401, 403))
    s, b = ask("GET", "/application", auth=me)
    check("sign-in", s == 200, b)
    check("live connection", live("/stream", auth=me) == 101 and live("/stream") != 101)
    if again:
        check("still there", "Kept app" in b, b)
    else:
        check("test data", status("POST", "/application", auth=me, body={"name": "Kept app"}) == 200)


def siyuan(me):
    wait("/check-auth")
    s, b = ask("POST", "/api/notebook/lsNotebooks", body={})
    check("closed without a sign-in", s == 401, (s, b))
    s, b = ask("POST", "/api/system/loginAuth", body={"authCode": "wrong"})
    check("wrong password", json.loads(b)["code"] != 0, b)
    s, b, r = ask("POST", "/api/system/loginAuth", body={"authCode": me[1]}, raw=True)
    check("sign-in", json.loads(b)["code"] == 0, b)
    cookie = {"Cookie": "; ".join(c.split(";")[0] for c in r.headers.get_all("Set-Cookie") or [])}
    s, b = ask("POST", "/api/notebook/lsNotebooks", body={}, headers=cookie)
    check("open with it", s == 200, b)
    way = "/ws?app=check&id=check&type=main"
    # Without the sign-in it opens as well, and SiYuan closes it at once (its log: "closed an unauthenticated session").
    check("live connection", live(way, headers=cookie) == 101)
    if again:
        check("still there", "Kept notes" in b, b)
    else:
        s, b = ask("POST", "/api/notebook/createNotebook", body={"name": "Kept notes"}, headers=cookie)
        check("test data", json.loads(b)["code"] == 0, b)


def openobserve(me):
    wait("/healthz")
    closed("/api/organizations", "/api/default/streams")
    check("wrong password", status("GET", "/api/organizations", auth=(me[0], "Complexpass#123")) == 401)
    s, b = ask("POST", "/auth/login", body={"name": me[0], "password": me[1]})
    check("sign-in", s == 200, b)
    check("open with it", status("GET", "/api/organizations", auth=me) == 200)
    if again:
        s, b = ask("GET", "/api/default/streams?type=logs", auth=me)
        check("still there", "kept_logs" in b, b)
    else:
        s, b = ask("POST", "/api/default/kept_logs/_json", auth=me, body=[{"level": "info", "log": "done"}])
        check("test data", s == 200 and '"successful":1' in b.replace(" ", ""), b)


def node_red(me):
    wait()
    closed("/flows", "/settings", "/nodes")
    check("no writing without a sign-in", status("POST", "/flows", body=[]) == 401)
    get = lambda name, password: ask("POST", "/auth/token", headers=FORM, body=form(
        client_id="node-red-editor", grant_type="password", scope="*", username=name, password=password))
    check("wrong password", all(get(*x)[0] in (400, 401, 403) for x in ((me[0], "x"), ("x", me[1]), (me[0], ""))))
    s, b = get(*me)
    check("sign-in", s == 200, b)
    h = bearer(json.loads(b)["access_token"])
    s, b = ask("GET", "/flows", headers=h)
    check("open with it", s == 200, b)
    check("live connection", live("/comms") == 101)
    if again:
        check("still there", "Kept flow" in b, b)
        s, b = ask("GET", "/credentials/http-request/c1", headers=h)
        check("stored password still readable", '"user":"u"' in b.replace(" ", ""), b)
    else:
        flow = [{"id": "t1", "type": "tab", "label": "Kept flow"},
                {"id": "c1", "type": "http request", "z": "t1", "x": 1, "y": 1, "wires": [[]], "credentials": {"user": "u", "password": "p"}}]
        check("test data", status("POST", "/flows", headers=h, body=flow) == 204)


def syncthing(me):
    wait("/rest/noauth/health")
    _, _, r = ask("GET", "/", raw=True)
    jar = {}

    def keep(r):
        jar.update(c.split(";")[0].split("=", 1) for c in r.headers.get_all("Set-Cookie") or [])

    def rest(method, path, body=None):  # as the page does it: every call carries the token from the cookie
        head = {"X-" + n: v for n, v in jar.items() if n.startswith("CSRF-Token")}
        return ask(method, path, body=body, headers=head | {"Cookie": "; ".join(f"{n}={v}" for n, v in jar.items())}, raw=True)

    keep(r)
    check("the page hands out its token", any(n.startswith("CSRF-Token") for n in jar), jar)
    for path in ("/rest/system/status", "/rest/config", "/rest/system/browse"):
        s, b, _ = rest("GET", path)
        check("closed without a sign-in: " + path, s in (401, 403) and "CSRF" not in b, (s, b))
    s, b, _ = rest("POST", "/rest/noauth/auth/password", {"username": me[0], "password": "x", "stayLoggedIn": False})
    check("wrong password", s == 403, (s, b))
    s, b, r = rest("POST", "/rest/noauth/auth/password", {"username": me[0], "password": me[1], "stayLoggedIn": False})
    check("sign-in", s == 204, (s, b))
    keep(r)
    s, b, _ = rest("GET", "/rest/config")
    check("open with it", s == 200, (s, b))
    if again:
        check("still there", "kept-folder" in b, b)
    else:
        s, b, _ = rest("POST", "/rest/config/folders", {"id": "kept-folder", "label": "Kept", "path": "~/Kept"})
        check("test data", s == 200, (s, b))


def anythingllm(me):
    wait("/api/ping")
    closed("/api/workspaces", "/api/system/local-files", "/api/system/api-keys")
    s, b = ask("POST", "/api/request-token", body={"password": "wrong"})
    check("wrong password", '"valid":true' not in b.replace(" ", ""), b)
    s, b = ask("POST", "/api/request-token", body={"password": me[1]})
    check("sign-in", s == 200 and '"valid":true' in b.replace(" ", ""), b)
    h = bearer(json.loads(b)["token"])
    s, b = ask("GET", "/api/workspaces", headers=h)
    check("open with it", s == 200, b)
    if again:
        check("still there", "Kept workspace" in b, b)
        s, b = ask("GET", "/api/setup-complete", headers=h)
        check("settings still there", "models.example.com" in b, b)
    else:
        check("test data", status("POST", "/api/workspace/new", headers=h, body={"name": "Kept workspace"}) == 200)
        s, b = ask("POST", "/api/system/update-env", headers=h, body={
            "LLMProvider": "ollama", "OllamaLLMBasePath": "http://models.example.com:11434", "OllamaLLMModelPref": "x", "OllamaLLMTokenLimit": 4096})
        check("settings", s == 200 and '"error":false' in b.replace(" ", ""), b)


def verdaccio(me):
    def login(name, password):  # as `npm login` does it
        path = "/-/user/org.couchdb.user:" + name
        user = {"_id": "org.couchdb.user:" + name, "name": name, "password": password, "type": "user", "roles": []}
        s, b = ask("PUT", path, body=user)
        if s == 409:
            s, b = ask("GET", path + "?write=true", auth=(name, password))
            if s == 200:
                s, b = ask("PUT", path + "/-rev/1", auth=(name, password), body=user)
        return s, b

    wait("/-/ping")
    closed("/is-odd", "/@types%2fnode")
    check("nobody else can register", login("visitor", "a-long-password")[0] >= 400)
    check("wrong password", login(me[0], "a-long-password")[0] >= 400)
    s, b = login(*me)
    check("sign-in", s == 201, (s, b))
    h = bearer(json.loads(b)["token"])
    s, b = ask("GET", "/is-odd", headers=h)
    check("package from npmjs.org", s == 200, b)
    print("  its address:", json.loads(b)["versions"]["3.0.1"]["dist"]["tarball"])
    if again:
        check("still there", status("GET", "/kept-package", headers=h) == 200)
    else:
        text, out = json.dumps({"name": "kept-package", "version": "1.0.0"}).encode(), io.BytesIO()
        with tarfile.open(fileobj=out, mode="w:gz") as archive:
            info = tarfile.TarInfo("package/package.json")
            info.size = len(text)
            archive.addfile(info, io.BytesIO(text))
        pack, file = out.getvalue(), "kept-package-1.0.0.tgz"
        one = {"name": "kept-package", "version": "1.0.0", "dist": {"tarball": f"{BASE}/kept-package/-/{file}", "shasum": hashlib.sha1(pack).hexdigest()}}
        s, b = ask("PUT", "/kept-package", headers=h, body={
            "_id": "kept-package", "name": "kept-package", "dist-tags": {"latest": "1.0.0"}, "versions": {"1.0.0": one},
            "_attachments": {file: {"content_type": "application/octet-stream", "data": base64.b64encode(pack).decode(), "length": len(pack)}}})
        check("test data", s == 201, (s, b))


def photoprism(me):
    wait("/api/v1/status")
    closed("/api/v1/photos?count=5", "/api/v1/settings", "/api/v1/albums?count=5")
    check("wrong password", status("POST", "/api/v1/session", body={"username": me[0], "password": "insecure"}) == 401)
    s, b = ask("POST", "/api/v1/session", body={"username": me[0], "password": me[1]})
    check("sign-in", s == 200, b)
    got = json.loads(b)
    h = {"X-Auth-Token": got.get("access_token") or got.get("session_id") or got.get("id")}
    s, b = ask("GET", "/api/v1/photos?count=5", headers=h)
    check("open with it", s == 200, b)
    check("live connection", live("/api/v1/ws") == 101)
    if again:
        check("still there", len(json.loads(b)) == 1, b)
        return
    path, line = f"/api/v1/users/{got['user']['UID']}/upload/abc123", "----line"
    data = (f'--{line}\r\nContent-Disposition: form-data; name="files"; filename="kept.jpg"\r\nContent-Type: image/jpeg\r\n\r\n').encode()
    data += base64.b64decode(PICTURE) + f"\r\n--{line}--\r\n".encode()
    s, b = ask("POST", path, headers=h | {"Content-Type": "multipart/form-data; boundary=" + line}, body=data, timeout=120)
    check("upload", s == 200, b)
    s, b = ask("PUT", path, headers=h, body={"albums": []}, timeout=180)
    check("import", s == 200, b)
    s, b = ask("GET", "/api/v1/photos?count=5", headers=h)
    check("test data", len(json.loads(b)) == 1, b)


def mealie(me):
    wait("/api/app/about", ok=lambda s: s == 200)
    closed("/api/users/self", "/api/recipes")
    s, b = ask("POST", "/api/users/register", body={"group": "Home", "household": "Family", "email": "v@example.com", "username": "visitor",
                                                    "fullName": "V", "password": "a-long-password", "passwordConfirm": "a-long-password"})
    check("nobody else can register", s in (401, 403), (s, b))
    get = lambda name, password: ask("POST", "/api/auth/token", headers=FORM, body=form(username=name, password=password))
    check("the makers' password is gone", get("changeme@example.com", "MyPassword")[0] == 401 and get("admin", "MyPassword")[0] == 401)
    s, b = get(*me)
    check("sign-in", s == 200, (s, b))
    h = bearer(json.loads(b)["access_token"])
    s, b = ask("GET", "/api/users/self", headers=h)
    check("open with it", s == 200 and json.loads(b)["admin"], b)
    if again:
        check("still there", status("GET", "/api/recipes/kept-soup", headers=h) == 200)
    else:
        s, b = ask("POST", "/api/recipes", headers=h, body={"name": "Kept soup"})
        check("test data", s == 201, (s, b))


def metube(me):
    wait()
    closed("/", "/version", "/history", "/socket.io/?EIO=4&transport=polling")
    check("open with it", status("GET", "/", auth=me) == 200 and status("GET", "/history", auth=me) == 200)
    s, b = ask("GET", "/socket.io/?EIO=4&transport=polling", auth=me)
    way = "/socket.io/?EIO=4&transport=websocket"
    check("live connection", '"sid"' in b and live(way, auth=me) == 101 and live(way) == 401, b)


def web_check(me):
    wait()
    closed("/", "/check", "/api", "/api/dns?url=example.com")
    check("open with it", status("GET", "/check", auth=me) == 200)
    s, b = ask("GET", "/api/dns?url=example.com", auth=me)
    check("a check runs", s == 200 and '"A"' in b, b)
    s, b = ask("GET", "/api/screenshot?url=example.com", auth=me, timeout=90)
    print("  screenshot:", s, len(b))


def dashy(me):
    wait()
    closed("/", "/conf.yml", "/config-manager/save")
    check("open with it", status("GET", "/", auth=me) == 200)
    s, b = ask("GET", "/conf.yml", auth=me)
    if again:
        check("still there", "Kept page" in b, b)
    else:
        page = "pageInfo:\n  title: Kept page\nsections:\n- name: One\n  items:\n  - title: Example\n    url: https://example.com\n"
        s, b = ask("POST", "/config-manager/save", auth=me, body={"config": page, "timestamp": "2026-12-27"})
        check("test data", s == 200 and '"success":true' in b.replace(" ", ""), (s, b))


def searxng(me):
    wait()
    closed("/", "/search?q=x", "/config", "/stats")
    check("open with it", status("GET", "/", auth=me) == 200)
    s, b = ask("GET", "/search?q=docker+compose", auth=me)
    check("a search answers", s == 200, s)
    print("  results:", b.count('<article class="result'))


PICTURE = "/9j/4AAQSkZJRgABAQAAAAAAAAD/2wBDAA0JCgsKCA0LCgsODg0PEyAVExISEyccHhcgLikxMC4pLSwzOko+MzZGNywtQFdBRkxOUlNSMj5aYVpQYEpRUk//2wBDAQ4ODhMREyYVFSZPNS01T09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT0//wAARCADwAUADASIAAhEBAxEB/8QAFwABAQEBAAAAAAAAAAAAAAAAAAIDBf/EABUQAQEAAAAAAAAAAAAAAAAAAAAR/8QAFwEBAQEBAAAAAAAAAAAAAAAAAAIDBv/EABYRAQEBAAAAAAAAAAAAAAAAAAAREv/aAAwDAQACEQMRAD8A7VKilcVl0FXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJUUqKVtlNXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJWdKilb5RV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVFKilbZRV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVnSopW2U1dKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlRSs6VtlFaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlRSopW2UVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlRSs6VtlNaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlRSopW+UVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlRSs6VtlNaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlaUrOlMlRSopW2UVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlZ0qKVtlFXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJUUqKVtlNXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJUUrOlbZRWlKzpTJWlKzpTJWlKzpTJWlKzpTJWlKzpTJWlKzpTJWlKzpTJWlKzpTJWlKzpTJWlKzpTJWlKzpTJWlKzpTJWlKzpTJWlKzpTJWlKzpTJWlKzpTJWlKzpTJWlKzpTJWlKzpTJUUqKVvlFXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJV0qKUyVdKilMlXSopTJX/9k="
if __name__ == "__main__":
    words = [w for w in sys.argv[1:] if w != "--again"]
    if len(words) != 4:
        sys.exit(__doc__)
    again, BASE = "--again" in sys.argv, words[1].rstrip("/")
    globals()[words[0].replace("-", "_")]((words[2], words[3]))
    print("BAD: " + "; ".join(bad) if bad else "all right")
    sys.exit(1 if bad else 0)
