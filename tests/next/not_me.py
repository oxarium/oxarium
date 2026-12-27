#!/usr/bin/env python3
"""The button "That was not me" in the mails about changes, on a whole server (new-version.sh).

    not_me.py before STATE.json OUT.jsonl      on the release from before: a visitor of two apps, with a password
    not_me.py after STATE.json OUT.jsonl       on this build: they are still there; what a link does, and what a press ends
    not_me.py restored STATE.json OUT.jsonl    the workspace's database as it was before the upgrade, and the button again

env: as upgrade.py, and FROM_VERSION, the release from before. The page in Chrome is in tests/one-server/hosted.mjs. A link takes
somebody's sign-ins away for seven days, so none is ever printed: what goes wrong names the step, never the link. STATE.json stays on
the runner.
"""
import datetime
import html
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import upgrade  # noqa: E402 - its paths lead to the others
from upgrade import apps, drive  # noqa: E402

LINK = re.compile(r"https://[^\s\"<>]+/not-me\?t=[\w-]+")
OVER = "This link has been used, or it is older than seven days"
PRESS = {"Sec-Fetch-Site": "same-origin"}
PEOPLE = ("ana", "budi", "citra")  # who presses, who notices nothing, and who presses after the restore
FROM = os.environ.get("FROM_VERSION", "")
HAD_IT = [int(n) for n in re.findall(r"\d+", FROM.partition("-")[0])] >= [0, 1, 1]  # the release from before has the button too

# Runs on the machine as root: the mails to an address after a moment, as a mail program reads them.
MAILS = """
import email, email.policy, json, os, sys
folder, address, after = sys.argv[1], sys.argv[2].lower(), int(sys.argv[3])
found = []
for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
    if not name.endswith(".eml") or int(name.split("-")[0]) <= after:
        continue
    with open(os.path.join(folder, name), "rb") as f:
        mail = email.message_from_binary_file(f, policy=email.policy.default)
    if address in str(mail["To"] or "").lower():
        parts = {part.get_content_type(): part.get_content() for part in mail.walk() if not part.is_multipart()}
        found.append([str(mail["Subject"]), parts.get("text/plain", ""), parts.get("text/html", "")])
print(json.dumps(found))
"""


class Browser(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


OPENER = None


def ask(method, url, headers, data=None):
    """The status and the text of an answer, whatever it is."""
    global OPENER
    if OPENER is None:
        OPENER = urllib.request.build_opener(urllib.request.HTTPSHandler(context=drive.tls()), Browser())
    request = urllib.request.Request(url, data=data, method=method, headers={"User-Agent": drive.BROWSER, **headers})
    try:
        with OPENER.open(request, timeout=30) as answer:
            return answer.status, answer.read().decode(errors="replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode(errors="replace")


class App:
    """A project's API host, asked as supabase-js asks it."""

    def __init__(self, ref):
        self.ref, self.host = ref, f"https://{ref}.apps.{drive.DOMAIN}"

    def call(self, method, path, body=None, bearer=None):
        headers = {"apikey": self.ref, "Content-Type": "application/json", **({"Authorization": f"Bearer {bearer}"} if bearer else {})}
        status, text = ask(method, self.host + path, headers, None if body is None else json.dumps(body).encode())
        return status, json.loads(text) if text[:1] in ("{", "[") else {}

    def right(self, method, path, body=None, bearer=None):
        status, answer = self.call(method, path, body, bearer)
        said = f"{named(status, answer)} {answer.get('msg') or ''}".strip()
        need(status in (200, 201, 204), f"{method} {path.split('?')[0]}: {said}")
        return answer

    def typed(self, email, password):
        return self.call("POST", "/auth/v1/token?grant_type=password", {"email": email, "password": password})

    def signs_in(self, email, password):
        status, session = self.typed(email, password)
        need(status == 200, f"the password signs in: {named(status, session)}")
        return session

    def refreshed(self, session):
        """A new pair in the place of the old one, or what the server says instead."""
        status, new = self.call("POST", "/auth/v1/token?grant_type=refresh_token", {"refresh_token": session["refresh_token"]})
        if status == 200:
            session.update(new)
        return "right" if status == 200 else named(status, new)

    def mailed(self, email, ask_for, kind):
        """The session that a mailed code gives."""
        since = drive.mailed_since()
        ask_for()
        code = drive.wait("a code by mail", lambda: drive.newest_code(email, since), seconds=60, every=1)
        return self.right("POST", "/auth/v1/verify", {"email": email, "token": code, "type": kind})


def named(status, answer):
    return f"{status} {answer.get('error_code') or answer.get('code') or answer.get('msg') or '' if isinstance(answer, dict) else ''}".strip()


def need(right, what):
    if not right:
        raise RuntimeError(LINK.sub("(a link)", what))


def is_(what, seen, wanted):
    need(seen == wanted, f"{what}: {seen}, not {wanted}")


def mails(email, since):
    said = drive.on_machine("python3", "-I", "-B", "-c", MAILS, os.environ["MAIL_DIR"], email, str(since))
    return json.loads(said or "[]")


def mail_about(email, since, about):
    return drive.wait(f"the mail: {about}", lambda: next((m for m in mails(email, since) if about in m[0]), None), seconds=60, every=1)


def joins(app, email):
    """An account with a password at this app. A mailed code proves the address: with that the accounts of one address are one
    person's, which a sign-up with a password alone does not do."""
    session = app.mailed(email, lambda: app.right("POST", "/auth/v1/otp", {"email": email, "create_user": True}), "email")
    password, _ = new_password(app, session)
    return {"id": session["user"]["id"], "password": password, "session": app.signs_in(email, password)}


def new_password(app, session):
    password, since = secrets.token_urlsafe(18), drive.mailed_since()
    app.right("PUT", "/auth/v1/user", {"password": password}, session["access_token"])
    return password, since


def workspace_database(state):
    """Its id and its name; people's accounts are in it, and no page of the console lists it by itself."""
    sql = f"SELECT id || ' ' || ref FROM databases WHERE kind = 'workspace' AND workspace_id = '{state['workspace']}' AND status <> 'deleting'"
    found = apps.platform(sql).split()
    need(len(found) == 2, "the console does not know the workspace's database")
    return found


# ---------------------------------------------------------------- pages behind a link


def page(link):
    return ask("GET", link, {"Accept": "text/html"})


def sent(link, headers):
    """The form of the page behind the link, with these headers of a browser."""
    place, _, t = link.partition("?t=")
    form = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "text/html"}
    return ask("POST", place, {**form, **headers}, urllib.parse.urlencode({"t": t}).encode())


def over(what, answer):
    need(answer[0] == 400 and OVER in answer[1], f"{what}: {answer[0]}, and the page does not say that nothing was changed")


# On the machine itself, which has another address than the runner: one link asked so often with GET and with HEAD.
FROM_THERE = """n=0; while [ $n -lt "$2" ]; do n=$((n+1)); curl -s -o /dev/null -w '%{http_code}\\n' "$5" --cacert /etc/oxarium/tls/ca.pem --resolve "$4" "$1"; done
n=0; while [ $n -lt "$3" ]; do n=$((n+1)); curl -sI -o /dev/null -w '%{http_code}\\n' --cacert /etc/oxarium/tls/ca.pem --resolve "$4" "$1"; done"""


def from_there(link, gets, heads=0):
    host = urllib.parse.urlsplit(link).netloc
    said = drive.on_machine("sh", "-c", FROM_THERE, "sh", link, str(gets), str(heads), f"{host}:443:{os.environ['EDGE']}", "-HAccept: text/html",
                            timeout=120).split()
    return {status: said.count(status) for status in sorted(set(said))}


# ---------------------------------------------------------------- the three parts


def before(state_path, out):
    state = upgrade.load(state_path)
    owner = drive.owner_of(state)  # some of this wants a sign-in of the last ten minutes

    def second_app():
        project = owner.call("POST", f"/v1/workspaces/{state['workspace']}/projects", {"name": "Second"})
        state["second"] = {"id": project["id"], "ref": project["ref"]}
        # Nothing of it runs here, as with an app for phones: it says itself where a mailed link leads.
        owner.call("PATCH", f"/v1/projects/{project['id']}/auth", {"redirect_uris": [f"https://second.{drive.DOMAIN}/auth/callback"]})
        drive.data_api(state_path, True)

    def visitors():
        apps_of_it = {"site": App(state["ref"]), "second": App(state["second"]["ref"])}
        drive.wait("sign-in at the second app", lambda: apps_of_it["second"].call("GET", "/auth/v1/settings")[0] == 200, seconds=120)
        for name in PEOPLE:
            state[name] = {"email": f"{name}@{drive.DOMAIN}"}
        for name, app in apps_of_it.items():
            began = time.time()
            for person in PEOPLE:
                state[person][name] = joins(app, state[person]["email"])
            if name == "site":
                time.sleep(max(0, began + 62 - time.time()))  # one code a minute to an address
        for person in PEOPLE:
            is_(f"{person} is one person at both apps", state[person]["site"]["id"], state[person]["second"]["id"])

    def mail_of_before():
        ana, site = state["ana"], App(state["ref"])
        ana["site"]["password"], since = new_password(site, ana["site"]["session"])
        ana["site"]["session"] = site.signs_in(ana["email"], ana["site"]["password"])
        subject, text, page_of_it = mail_about(ana["email"], since, "password")
        link = LINK.search(text)
        need(bool(link) == ("not-me" in page_of_it) == HAD_IT, f"the mail of {FROM}: {'a' if link else 'no'} button")
        state["mailed_before"] = link and link.group()
        return {"mail": subject, "button": HAD_IT}

    def backed_up():
        """Something to go back to: what comes after it is in the log of changes."""
        path = f"/v1/databases/{workspace_database(state)[0]}/backups"
        drive.wait("a backup asked for", lambda: owner.call("POST", path, {}, expect=(202, 204, 409)) is None, seconds=180, every=5)
        drive.wait("a backup of the workspace's database", lambda: owner.call("GET", path).get("earliest_restore_at"), seconds=300, every=5)

    ok = apps.step(out, "a second app in the workspace, and rows that signed-in people read (the Data API)", second_app)
    ok = ok and apps.step(out, "three people sign in to both apps with a mailed code, and give themselves a password at each", visitors)
    ok = ok and apps.step(out, "one of them has a new password, and the release from before mails it", mail_of_before)
    ok = ok and apps.step(out, "the workspace's database has a backup", backed_up)
    time.sleep(2)
    state["before_the_upgrade"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    upgrade.save(state, state_path)
    return ok


def after(state_path, out):
    state = upgrade.load(state_path)
    owner = drive.owner_of(state)  # some of this wants a sign-in of the last ten minutes
    site, second = App(state["ref"]), App(state["second"]["ref"])
    ana, budi = state["ana"], state["budi"]
    links, totp = {}, {}
    account = f"/v1/projects/{state['project']}/users/{ana['site']['id']}"

    def rows(person):
        return site.call("GET", "/rest/v1/tasks?select=title", bearer=person["site"]["session"]["access_token"])[0]

    def events():
        return owner.call("GET", account)["events"]

    def still_here():
        for person in (state[name] for name in PEOPLE):
            for app, name in ((site, "site"), (second, "second")):
                is_(f"{person['email']} stays signed in at {name}", app.refreshed(person[name]["session"]), "right")
                app.signs_in(person["email"], person[name]["password"])

    def button():
        """What somebody else does who knows the password: another one, and an authenticator app."""
        ana["before"] = ana["site"]["password"]
        ana["site"]["password"], since = new_password(site, site.signs_in(ana["email"], ana["before"]))
        subject, text, page_of_it = mail_about(ana["email"], since, "password")
        in_text, in_page = set(LINK.findall(text)), set(LINK.findall(html.unescape(page_of_it)))
        need(len(in_text) == 1 and in_text == in_page, f"{len(in_text)} links in the text, {len(in_page)} in the page, the same: {in_text == in_page}")
        links["first"] = in_text.pop()
        need(links["first"].startswith(f"{site.host}/auth/v1/not-me?t="), "the link is not at the app's API host")
        status, said = page(links["first"])
        wanted = ["That was not me", "This signs you out of every app of ", "your passwords stop working in all of them", "An authenticator app stays"]
        missing = [w for w in wanted if w not in html.unescape(said)]
        need(status == 200 and not missing, f"the page: {status}, without: {missing}")

        session = site.signs_in(ana["email"], ana["site"]["password"])
        since = drive.mailed_since()
        factor = site.right("POST", "/auth/v1/factors", {"factor_type": "totp", "friendly_name": "a phone"}, session["access_token"])
        challenge = site.right("POST", f"/auth/v1/factors/{factor['id']}/challenge", {}, session["access_token"])
        code = drive.totp(factor["totp"]["secret"])
        site.right("POST", f"/auth/v1/factors/{factor['id']}/verify", {"challenge_id": challenge["id"], "code": code}, session["access_token"])
        totp["id"] = factor["id"]
        links["later"] = LINK.search(mail_about(ana["email"], since, "authenticator app")[1]).group()
        for name, app in (("site", site), ("second", second)):
            ana[name]["session"] = app.signs_in(ana["email"], ana[name]["password"])
        return {"mail": subject}

    def nothing_changed():
        for name, app in (("site", site), ("second", second)):
            is_(f"the session at {name}", app.refreshed(ana[name]["session"]), "right")
            app.signs_in(ana["email"], ana[name]["password"])
        is_("rows with the token", rows(ana), 200)
        need(not [e for e in events() if e["kind"] == "not_me"], "the events know of a press")

    def scanner():
        seen = from_there(links["first"], 50, 10)
        is_("50 GET and 10 HEAD from another address", seen, {"200": 60})
        nothing_changed()

    def other_pages():
        origin = {"Origin": "https://example.org"}
        for what, headers in (("nothing", {}), ("another Origin", origin), ("cross-site", {"Sec-Fetch-Site": "cross-site", **origin})):
            is_(f"the form with {what}", sent(links["first"], headers)[0], 403)
        nothing_changed()

    def made_up():
        first = links["first"]
        altered = first[:-6] + ("A" if first[-6] != "A" else "B") + first[-5:]
        elsewhere = first.replace(site.host, second.host)
        for what, link in (("one letter is another", altered), ("at the other app's host", elsewhere)):
            over(what, page(link))
            over(f"{what}, pressed", sent(link, {**PRESS, "Origin": "https://" + urllib.parse.urlsplit(link).netloc}))
        nothing_changed()

    def pressed():
        status, said = sent(links["first"], {**PRESS, "Origin": site.host})
        need(status == 200 and "Everybody is signed out" in said, f"the press: {status}")
        links["pressed"] = time.time()
        over("the same link again", sent(links["first"], {**PRESS, "Origin": site.host}))
        over("the link of the later mail", sent(links["later"], {**PRESS, "Origin": site.host}))

    def rows_end():
        """An access token lasts ten minutes. The database is told, and gives it nothing any more."""
        drive.wait("no rows for the token of before", lambda: rows(ana) in (401, 403), seconds=30, every=0.5)
        took = round(time.time() - links["pressed"], 1)
        need(took <= 10, f"the token of before read rows for {took} s")
        return {"after_s": took, "says": rows(ana)}

    def ended():
        for name, app in (("site", site), ("second", second)):
            is_(f"the password at {name}", named(*app.typed(ana["email"], ana[name]["password"])), "400 invalid_credentials")
            is_(f"the session at {name}", app.refreshed(ana[name]["session"]), "400 refresh_token_not_found")
        is_("the password from before the change", named(*site.typed(ana["email"], ana["before"])), "400 invalid_credentials")

    def back():
        session = site.mailed(ana["email"], lambda: site.right("POST", "/auth/v1/otp", {"email": ana["email"], "create_user": False}), "email")
        is_("the account", session["user"]["id"], ana["site"]["id"])
        factors = site.right("GET", "/auth/v1/user", bearer=session["access_token"]).get("factors") or []
        is_("the authenticator app", [f["id"] for f in factors if f["status"] == "verified"], [totp["id"]])
        said = named(*site.call("PUT", "/auth/v1/user", {"password": secrets.token_urlsafe(18)}, session["access_token"]))
        is_("a change without its code", said, "401 insufficient_aal")

    def beside():
        for name, app in (("site", site), ("second", second)):
            is_(f"the other visitor's session at {name}", app.refreshed(budi[name]["session"]), "right")
            app.signs_in(budi["email"], budi[name]["password"])
        is_("the other visitor's rows", rows(budi), 200)

    def written():
        found = [e for e in events() if e["kind"] == "not_me"]
        need(len(found) == 1 and found[0].get("by") == "user" and found[0].get("about") == "password_changed" and found[0].get("changed_at"),
             f"the account's events: {json.dumps(found)[:300]}")

        def entry():
            rows_of_it = owner.call("GET", f"/v1/workspaces/{state['workspace']}/audit?action=user.not_me")["data"]
            return [e for e in rows_of_it if e["action"] == "user.not_me"]

        entries = drive.wait("the audit log", entry, seconds=90, every=3)
        is_("entries in the audit log", len(entries), 1)
        is_("who did it", (entries[0].get("metadata") or {}).get("actor"), "user")
        return {"audit_after_s": round(time.time() - links["pressed"])}

    def of_before():
        """Pressed when the server has another release. It is older than the mail whose button was pressed, so it still counts."""
        links["before"] = state["mailed_before"]
        status, said = page(links["before"])
        need(status == 200 and "That was not me" in html.unescape(said), f"its page: {status}")
        status, said = sent(links["before"], {**PRESS, "Origin": site.host})
        need(status == 200 and "Everybody is signed out" in said, f"the press: {status}")
        over("the same link again", sent(links["before"], {**PRESS, "Origin": site.host}))

    def journals():
        logs = drive.on_machine("sh", "-c", "journalctl --no-pager -o cat -u 'oxarium-*' -u 'postgresql@*' -u containerd; cat /var/log/oxarium-node/*.log 2>/dev/null || true", timeout=120)
        need(len(logs) > 1000, "there is no journal to look through")
        need("not-me?t=" not in logs, f"a link stands in a journal, {logs.count('not-me?t=')} times")
        need(not [link for name, link in links.items() if name != "pressed" and link.partition("?t=")[2] in logs], "the secret of a link stands in a journal")
        return {"looked_through_kb": len(logs) // 1024}

    def guesses():
        """The last one: this address has to wait a minute after it, for the codes of a sign-in too."""
        place = links["first"].partition("?t=")[0]
        seen = [page(f"{place}?t={secrets.token_urlsafe(57)}")[0] for _ in range(40)]
        need(400 in seen and seen[-1] == 429, f"40 made-up links: {seen.count(400)} times 400, and the last {seen[-1]}")
        is_("the good one from another address meanwhile", from_there(links["first"], 1), {"200": 1})
        time.sleep(65)
        return {"answered": seen.count(400)}

    steps = [
        ("not me: who was signed in before the upgrade still is, and the passwords work", still_here),
        ("not me: the mail about a new password has one link, the same in both parts, and its page says what it does", button),
        ("not me: a mail scanner opens the link sixty times, and nothing changes", scanner),
        ("not me: a form that does not come from that page is refused", other_pages),
        ("not me: a link that was altered, or brought to another app, does nothing", made_up),
        ("not me: the press on the first mail counts, once, and the later mail's link is over with it", pressed),
        ("not me: the Data API gives nothing for the token of before", rows_end),
        ("not me: no password signs in any more, and no session goes on, at both apps", ended),
        ("not me: with a mailed code they are back, and the authenticator app has stayed", back),
        ("not me: another visitor of both apps has noticed nothing", beside),
        ("not me: the console and the audit log say that the owner said so", written),
        *([("not me: the link of a mail from before the upgrade counts, once", of_before)] if state.get("mailed_before") else []),
        ("not me: no link in a journal", journals),
        ("not me: made-up links make one address wait, and no other", guesses),
    ]
    if not apps.step(out, *steps[0]) or not apps.step(out, *steps[1]):
        return False
    ok = all([apps.step(out, *one) for one in steps[2:]])
    upgrade.save(state, state_path)
    return ok


def restored(state_path, out):
    state = upgrade.load(state_path)
    owner, site, ana, citra = drive.owner_of(state), App(state["ref"]), state["ana"], state["citra"]

    def brought_back():
        database, ref = workspace_database(state)
        path, moment = f"/v1/databases/{database}", datetime.datetime.fromisoformat(state["before_the_upgrade"])

        def reached():
            latest = owner.call("GET", f"{path}/backups").get("latest_restore_at")
            return latest and datetime.datetime.fromisoformat(latest) >= moment

        drive.wait("the log of changes up to that moment", reached, seconds=300, every=5)
        owner.call("POST", f"{path}/restore/in-place", {"target": {"time": state["before_the_upgrade"]}, "confirm_name": ref})
        time.sleep(5)
        drive.wait("the database after its restore", lambda: owner.call("GET", path)["status"] in ("ready", "sleeping"), seconds=600, every=2)

        def of_then():
            """A press has ended this password since: it signs in only where the database is the one of that moment."""
            try:
                return site.typed(ana["email"], ana["before"])[0] == 200
            except OSError:  # nobody answers yet
                return False

        drive.wait("a sign-in with the password of then", of_then, seconds=180, every=5)

    def works_again():
        password, since = new_password(site, site.signs_in(citra["email"], citra["site"]["password"]))
        link = LINK.search(mail_about(citra["email"], since, "password")[1])
        need(link, "the mail has no button")
        status, said = sent(link.group(), {**PRESS, "Origin": site.host})
        need(status == 200 and "Everybody is signed out" in said, f"the press: {status}")
        is_("the password after it", named(*site.typed(citra["email"], password)), "400 invalid_credentials")

    ok = apps.step(out, "not me: the workspace's database goes back to a moment before the upgrade, and the password of then signs in", brought_back)
    return ok and apps.step(out, "not me: a change after that has its button, and the press works", works_again)


if __name__ == "__main__":
    parts = {"before": before, "after": after, "restored": restored}
    if len(sys.argv) != 4 or sys.argv[1] not in parts:
        sys.exit(__doc__)
    apps.names_lead_to_the_edge()
    sys.exit(0 if parts[sys.argv[1]](*sys.argv[2:]) else 1)
