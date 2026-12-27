#!/usr/bin/env python3
"""Signs in to an app the way a person does, and looks whether anything opens without it.

    python3 -I signin-d.py <slug> <address> <user> <password> [--again]

It leaves a little test data in the app; with --again it looks for that data (after a restart or an update).
Exit 0: all right. For an app that has a password only, give "" as the user; for one that has no sign-in in its settings, "" twice.
INSECURE=1 skips the check of the certificate.

From the line "for the apps whose sign-in is a page" on, it can go into the gate's file as it is: it uses BASE, FORM, again,
ask, status, wait, check, closed, form and bearer from there.
"""
import base64, http.client, json, os, ssl, sys, time, urllib.parse

again, bad = False, []
FORM = {"Content-Type": "application/x-www-form-urlencoded"}


# --- the same as in list b's file


def connect(timeout=60):
    u = urllib.parse.urlsplit(BASE)
    if u.scheme == "http":
        return http.client.HTTPConnection(u.hostname, u.port or 80, timeout=timeout)
    trust = ssl._create_unverified_context() if os.environ.get("INSECURE") else None
    return http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=timeout, context=trust)


def ask(method, path, body=None, headers=None, auth=None, timeout=60, raw=False):
    h = dict(headers or {})
    if auth:
        h["Authorization"] = "Basic " + base64.b64encode(":".join(auth).encode()).decode()
    if isinstance(body, (dict, list)):
        body = json.dumps(body)
        h.setdefault("Content-Type", "application/json")
    if method != "GET":
        h.setdefault("Origin", BASE)  # as a browser does
    c = connect(timeout)
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    data = r.read()
    print(" ", method, path[:80], "->", r.status, flush=True)
    return (r.status, data.decode("utf-8", "replace"), r) if raw else (r.status, data.decode("utf-8", "replace"))


def status(method, path, **how):
    return ask(method, path, **how)[0]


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


# --- for the apps whose sign-in is a page: a browser that keeps cookies, follows redirects and fills in forms
import html.parser, re  # noqa: E402


class Forms(html.parser.HTMLParser):
    """The forms of a page: where each one goes, and its fields with what a browser would send."""

    def __init__(self, page):
        super().__init__()
        self.all, self.select = [], None
        self.feed(page)

    def handle_starttag(self, tag, attributes):
        a = dict(attributes)
        if tag == "form":
            self.all.append({"action": a.get("action"), "fields": {}, "user": None, "password": None, "button": None})
        elif self.all and tag == "option" and self.select and ("selected" in a or self.select not in self.all[-1]["fields"]):
            self.all[-1]["fields"][self.select] = a.get("value") or ""
        elif self.all and a.get("name") and tag in ("input", "button", "textarea", "select"):
            f, name = self.all[-1], a["name"]
            kind = (a.get("type") or ("submit" if tag == "button" else "text")).lower() if tag in ("input", "button") else tag
            if kind == "select":
                self.select = name
            elif kind == "submit":  # of several buttons a person presses one
                if not f["button"]:
                    f["button"] = name
                    f["fields"][name] = a.get("value") or ""
            elif kind not in ("button", "image", "file", "reset") and (kind not in ("checkbox", "radio") or "checked" in a):
                f["fields"][name] = a.get("value") or ("on" if kind == "checkbox" else "")
                if kind == "password":
                    f["password"] = f["password"] or name
                elif kind in ("text", "email"):
                    f["user"] = f["user"] or name

    def handle_endtag(self, tag):
        if tag == "select":
            self.select = None


def asks(page):
    return re.search(r"<input[^>]*type=[\"']?password", page) is not None


BROWSER = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)", "Accept": "text/html,application/json;q=0.9,*/*;q=0.8", "Accept-Language": "en"}


class Visit:
    def __init__(self):
        self.cookies, self.path = {}, "/"

    def ask(self, method, path, body=None, headers=None, timeout=90):
        headers = BROWSER | (headers or {})
        for _ in range(12):
            h = headers | ({"Cookie": "; ".join(f"{n}={v}" for n, v in self.cookies.items())} if self.cookies else {})
            if method != "GET":
                h |= {"Referer": BASE + path, "Sec-Fetch-Site": "same-origin"}
            s, b, r = ask(method, path, body=body, headers=h, timeout=timeout, raw=True)
            for c in r.headers.get_all("Set-Cookie") or []:
                name, _, value = c.split(";")[0].partition("=")
                self.cookies[name.strip()] = value.strip()
            self.path, to = path, r.headers.get("Location")
            if s not in (301, 302, 303, 307, 308) or not to:
                break
            to = urllib.parse.urlsplit(urllib.parse.urljoin(BASE + path, to))
            if to.scheme == "http" and BASE == "https://" + to.netloc:
                print("NOTE it redirects to", to.geturl(), "and only the proxy brings the visitor back to https", flush=True)
            elif f"{to.scheme}://{to.netloc}" != BASE:
                check("redirects stay at the address of the app", False, to.geturl())
                break
            path = (to.path or "/") + ("?" + to.query if to.query else "")
            if s < 307:
                method, body = "GET", None
                headers.pop("Content-Type", None)
        return s, b

    def send(self, f, values, page, headers=None):
        to = urllib.parse.urlsplit(urllib.parse.urljoin(BASE + self.path, f["action"] or self.path))
        token = re.search(r"<meta name=\"csrf-token\" content=\"([^\"]+)\"", page)
        h = FORM | ({"X-CSRF-TOKEN": token.group(1)} if token else {}) | (headers or {})
        return self.ask("POST", (to.path or "/") + ("?" + to.query if to.query else ""), body=form(**(f["fields"] | values)), headers=h)

    def fill(self, path, values, action=None):
        """Opens a page, fills in the form that has these fields (or goes to `action`), and sends it."""
        s, b = self.ask("GET", path)
        for f in Forms(b).all:
            if (f["action"] or "").endswith(action) if action else all(name in f["fields"] for name in values):
                return self.send(f, values, b)
        return s, "no such form: " + b[:500]

    def sign_in(self, path, user, password, headers=None):
        s, b = self.ask("GET", path)
        for f in Forms(b).all:
            if f["password"]:
                return self.send(f, {f["user"]: user, f["password"]: password}, b, headers)
        return s, "no form that asks for a password: " + b[:500]


def page_of(path):
    return path.split("?")[0].rstrip("/")


def private(*paths):
    """Like `closed`, for pages: refused, not there, or somebody without a sign-in is sent elsewhere. Says where that is."""
    for path in paths:
        v = Visit()
        s, b = v.ask("GET", path)
        away = page_of(v.path) != page_of(path)
        check("closed without a sign-in: " + path, s in (401, 403, 404) or asks(b) or away, (s, v.path, b))
    return page_of(v.path) if away else None


def by_page(me, way, inside, known=(), headers=None):
    """Signs in at the page `way`. `inside` is a page that refuses everybody else, asks them for a password or sends them elsewhere."""
    elsewhere = private(inside)

    def enter(who):
        v = Visit()
        v.sign_in(way, *who, headers=headers)
        s, b = v.ask("GET", inside)
        return v, s == 200 and (not asks(b) if elsewhere is None else page_of(v.path) != elsewhere), (s, v.path, b)

    for who in [*known, (me[0], "a-wrong-password")]:
        check(f"{who[0]} / {who[1]} does not let in", not enter(who)[1])
    v, ok, got = enter(me)
    check("sign-in", ok, got)
    return v


# --- one function per app: `me` is (user, password)


def akaunting(me):
    wait("/auth/login")
    private("/install", "/1/settings/company")
    by_page(me, "/auth/login", "/", known=[(me[0], "password")], headers={"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"})


def answer(me):
    wait("/answer/api/v1/siteinfo", ok=lambda s: s == 200)  # its set-up answers for a second after it is done
    way = "/answer/admin/api/siteinfo/general"
    closed(way, "/answer/admin/api/users/page")
    check("wrong password", status("POST", "/answer/api/v1/user/login/email", body={"e_mail": me[0], "pass": "a-wrong-password"}) != 200)
    s, b = ask("POST", "/answer/api/v1/user/login/email", body={"e_mail": me[0], "pass": me[1]})
    check("sign-in", s == 200, b)
    h = {"Authorization": json.loads(b)["data"]["access_token"]}
    s, b = ask("GET", way, headers=h)
    check("open with it", s == 200, b)
    if again:
        check("still there", "Kept line" in b, b)
    else:
        s, b = ask("PUT", way, headers=h, body=json.loads(b)["data"] | {"short_description": "Kept line"})
        check("test data", s == 200, b)


def drupal(me):
    wait()
    s, b = Visit().ask("GET", "/core/install.php")
    check("nobody else can install it", "already installed" in b.lower(), (s, b))
    by_page(me, "/user/login", "/admin/people", known=[(me[0], "admin")])


def easyappointments(me):
    def enter(who):
        v = Visit()
        token = token_of(v.ask("GET", "/index.php/login")[1])
        s, b = v.ask("POST", "/index.php/login/validate", body=form(**token, username=who[0], password=who[1]), headers=FORM)
        return v, '"success":true' in b, b

    def token_of(page):
        return {"csrf_token": (re.findall(r'"csrf_token":"([^"]+)"', page) or [""])[0]}

    wait()
    private("/index.php/installation", "/index.php/calendar")
    for who in (("administrator", "administrator"), (me[0], "a-wrong-password")):
        check(f"{who[0]} / {who[1]} does not let in", not enter(who)[1])
    v, ok, got = enter(me)
    check("sign-in", ok, got)
    s, b = v.ask("GET", "/index.php/calendar")
    check("open with it", s == 200 and not asks(b), (s, v.path, b))
    token = token_of(b)
    if again:
        s, b = v.ask("POST", "/index.php/service_categories/search", body=form(**token, keyword="Kept"), headers=FORM)
        check("still there", "Kept category" in b, b)
    else:
        s, b = v.ask("POST", "/index.php/service_categories/store", body=form(**token, **{"service_category[name]": "Kept category"}), headers=FORM)
        check("test data", '"success":true' in b, b)


def etherpad(me):
    wait()
    closed("/", "/p/kept", "/admin/")
    for who in (("admin", "changeme1"), ("user", "changeme1"), (me[0], "a-wrong-password")):
        check(f"{who[0]} / {who[1]} does not let in", status("GET", "/p/kept", auth=who) == 401)
    s, b = ask("GET", "/p/kept", auth=me)
    check("open with it", s == 200, b)


def evolution_api(me):
    wait()
    closed("/instance/fetchInstances")
    check("the usual key does not let in", status("GET", "/instance/fetchInstances", headers={"apikey": "429683C4C977415CAAFCCE10F7D57E11"}) == 401)
    s, b = ask("GET", "/instance/fetchInstances", headers={"apikey": me[1]})
    check("open with it", s == 200, b)
    if again:
        check("still there", '"kept"' in b, b)
    else:
        s, b = ask("POST", "/instance/create", headers={"apikey": me[1]}, body={"instanceName": "kept", "integration": "WHATSAPP-BAILEYS", "qrcode": False})
        check("test data", s == 201, (s, b))


def ghostfolio(me):  # nothing under `login`: the first visitor becomes the admin
    wait("/api/v1/health")
    closed("/api/v1/user", "/api/v1/admin", "/api/v1/portfolio/holdings")
    s, b = ask("POST", "/api/v1/user", body={})
    got = json.loads(b) if s == 201 else {}
    check("a later visitor is no admin" if again else "the first visitor is the admin", got.get("role") == ("USER" if again else "ADMIN"), (s, b))
    h = bearer(got.get("authToken", ""))
    check("open with it", status("GET", "/api/v1/user", headers=h) == 200)
    check("the admin's page", (status("GET", "/api/v1/admin", headers=h) == 200) != again)


def glpi(me):
    wait()
    private("/install/install.php", "/front/user.php")
    by_page(me, "/index.php", "/front/central.php", known=[("glpi", "glpi"), ("tech", "tech"), ("normal", "normal"), ("post-only", "postonly")])


def healthchecks(me):
    wait("/accounts/login/")
    closed("/accounts/signup/csrf/")
    v = by_page(me, "/accounts/login/", "/admin/", known=[(me[0], "password")])
    if not again:
        s, b = v.fill("/", {"name": "Kept project"}, action="/projects/add/")
        check("test data", s == 200, (s, b))
    s, b = v.ask("GET", "/")
    check("still there" if again else "open with it", "Kept project" in b, b)


def hedgedoc(me):
    def enter(who):
        v = Visit()
        v.ask("POST", "/login", body=form(email=who[0], password=who[1]), headers=FORM)
        s, b = v.ask("GET", "/me")
        return v, '"status":"ok"' in b, b

    wait("/status")
    private("/new", "/me/export")
    s, b = Visit().ask("POST", "/register", body=form(email="visitor@example.com", password="a-long-password"), headers=FORM)
    check("nobody else can register", s in (401, 403, 404), (s, b))
    check("wrong password", not enter((me[0], "a-wrong-password"))[1])
    for _ in range(6):  # the first start makes the account when the page is open already
        v, ok, got = enter(me)
        if ok:
            break
        time.sleep(5)
    check("sign-in", ok, got)
    if again:
        s, b = v.ask("GET", "/me/export")
        check("still there", "Kept note" in b, (s, len(b)))
    else:
        s, b = v.ask("POST", "/new", body="# Kept note\n", headers={"Content-Type": "text/markdown"})
        check("test data", s == 200, (s, b))


def joomla(me):
    wait()
    check("the site opens", Visit().ask("GET", "/")[0] == 200)
    private("/installation/index.php")
    by_page(me, "/administrator/index.php", "/administrator/index.php?option=com_users&view=users", known=[(me[0], "admin")])


def kimai(me):
    wait("/en/login")
    v = by_page(me, "/en/login", "/en/admin/tags/", known=[(me[0], "admin")])
    if not again:
        v.fill("/en/wizard/profile", {"form[reload]": "0"})  # the first sign-in asks for the language and the time zone
        s, b = v.fill("/en/admin/tags/create", {"tag_edit_form[name]": "kept-tag"})
        check("test data", s == 200, (s, b))
    s, b = v.ask("GET", "/en/admin/tags/")
    check("still there" if again else "open with it", "kept-tag" in b, (s, b))


def leantime(me):
    wait("/auth/login")
    private("/install")
    v = by_page(me, "/auth/login", "/users/showAll", known=[(me[0], "leantime")])
    if not again:
        s, b = v.fill("/clients/newClient", {"name": "Kept client"})
        check("test data", s == 200, (s, b))
    s, b = v.ask("GET", "/clients/showAll")
    check("still there" if again else "open with it", "Kept client" in b, (s, b))


def monica(me):
    wait()
    private("/register")
    v = by_page(me, "/", "/people", known=[("admin@admin.com", "admin0"), (me[0], "password")])
    if not again:
        s, b = v.fill("/people/add", {"first_name": "Kept", "last_name": "Person", "save": "true"}, action="/people")
        check("test data", s == 200 and "Kept" in b, (s, b))
    s, b = v.ask("GET", "/people/list")
    check("still there" if again else "open with it", "Kept" in b, (s, b))


def nocobase(me):
    how = {"X-Authenticator": "basic"}
    wait("/api/__health_check", ok=lambda s: s == 200)
    closed("/api/users:list", "/api/collections:list")
    s, b = ask("POST", "/api/auth:signUp", headers=how, body={"username": "visitor", "password": "a-long-password", "confirm_password": "a-long-password"})
    check("nobody else can sign up", s == 403, (s, b))
    for who in (("admin@nocobase.com", "admin123"), (me[0], "admin123")):
        check(f"{who[0]} / {who[1]} does not let in", status("POST", "/api/auth:signIn", headers=how, body={"account": who[0], "password": who[1]}) == 401)
    s, b = ask("POST", "/api/auth:signIn", headers=how, body={"account": me[0], "password": me[1]})
    check("sign-in", s == 200, (s, b))
    h = bearer(json.loads(b)["data"]["token"]) | how
    s, b = ask("GET", "/api/users:list?pageSize=100", headers=h)
    check("open with it", s == 200, (s, b))
    if again:
        check("still there", "kept-user" in b, b)
    else:
        s, b = ask("POST", "/api/users:create", headers=h, body={"username": "kept-user", "nickname": "Kept", "password": "a-long-password"})
        check("test data", s == 200, (s, b))


def prestashop(me):
    wait("/admin-dev/", ok=lambda s: s < 400)
    s, b = Visit().ask("GET", "/", headers={"Accept": "text/html"})  # to anybody who also takes JSON it sends data
    check("the shop opens", s == 200 and len(b) > 20000, (s, b))
    by_page(me, "/admin-dev/", "/admin-dev/", known=[("demo@prestashop.com", "prestashop_demo")])


def redmine(me):
    wait("/login")
    private("/projects", "/users")
    v = by_page(me, "/login", "/admin", known=[(me[0], "admin")])
    if not again:
        s, b = v.fill("/projects/new", {"project[name]": "Kept project", "project[identifier]": "kept-project"})
        check("test data", s == 200, (s, b))
    s, b = v.ask("GET", "/projects")
    check("still there" if again else "open with it", "Kept project" in b, (s, b))


def shlink(me):
    wait("/rest/health")
    way = "/rest/v3/short-urls"
    closed(way, "/rest/v3/visits")
    check("wrong key", status("GET", way, headers={"X-Api-Key": "a-wrong-key"}) == 401)
    s, b = ask("GET", way, headers={"X-Api-Key": me[1]})
    check("open with it", s == 200, b)
    if not again:
        s, b = ask("POST", way, headers={"X-Api-Key": me[1]}, body={"longUrl": "https://example.com/kept", "customSlug": "kept"})
        check("test data", s == 200, (s, b))
        print("  the short address:", json.loads(b).get("shortUrl"))
    s, b, r = ask("GET", "/kept", raw=True)
    check("the short link leads on", s in (301, 302) and r.headers.get("Location") == "https://example.com/kept", (s, b))


def unleash(me):
    wait("/health")
    closed("/api/admin/projects", "/api/admin/user")
    for who in (("admin", "unleash4all"), (me[0], "a-wrong-password")):
        check(f"{who[0]} / {who[1]} does not let in", status("POST", "/auth/simple/login", body={"username": who[0], "password": who[1]}) == 401)
    v = Visit()
    s, b = v.ask("POST", "/auth/simple/login", body={"username": me[0], "password": me[1]})
    check("sign-in", s == 200, b)
    way = "/api/admin/projects/default/features"
    s, b = v.ask("GET", way)
    check("open with it", s == 200, b)
    if again:
        check("still there", "kept-flag" in b, b)
    else:
        s, b = v.ask("POST", way, body={"name": "kept-flag", "type": "release"})
        check("test data", s == 201, (s, b))


def wallabag(me):
    wait("/login")
    private("/register/")
    v = by_page(me, "/login", "/unread/list", known=[("wallabag", "wallabag")])
    if not again:
        s, b = v.fill("/unread/list", {"entry[url]": "https://example.com/kept"})
        check("test data", s == 200, (s, b))
    s, b = v.ask("GET", "/all/list")
    check("still there" if again else "open with it", "example.com" in b, (s, b))


def yourls(me):
    def api(who, **how):  # POST: what stands in the address is in the web server's log
        return ask("POST", "/yourls-api.php", body=form(username=who[0], password=who[1], format="json", **how), headers=FORM)

    wait("/admin/")
    by_page(me, "/admin/", "/admin/tools.php", known=[("username", "password")])
    check("wrong password at the API", api((me[0], "a-wrong-password"), action="stats")[0] == 403)
    if not again:
        s, b = api(me, action="shorturl", url="https://example.com/kept", keyword="kept")
        check("test data", '"status":"success"' in b, (s, b))
    s, b, r = ask("GET", "/kept", raw=True)
    check("the short link leads on", s in (301, 302) and r.headers.get("Location") == "https://example.com/kept", (s, b))


if __name__ == "__main__":
    words = [w for w in sys.argv[1:] if w != "--again"]
    if len(words) != 4:
        sys.exit(__doc__)
    again, BASE = "--again" in sys.argv, words[1].rstrip("/")
    globals()[words[0].replace("-", "_")]((words[2], words[3]))
    print("BAD: " + "; ".join(bad) if bad else "all right")
    sys.exit(1 if bad else 0)
