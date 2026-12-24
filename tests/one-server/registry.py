"""The registry on the server, the API side of registry.sh (self-host.md "The registry on the server").

    registry.py prepare STATE.json REGISTRY.json   a project with a database, and the tokens of the test
    registry.py refusals REGISTRY.json OUT.json    what the token service and the registry answer to
                                                   whoever may not push to the project
    registry.py images REGISTRY.json DEPLOYMENT    the images of a deployment, as JSON
    registry.py wait REGISTRY.json DEPLOYMENT      until the deployment is ready (exit 1 if it fails)
    registry.py approve STATE.json REGISTRY.json DEPLOYMENT
                                                   a token's deployment to production waits for a human:
                                                   the deploy token may not approve it, the owner does;
                                                   prints the result line (JSON)
    registry.py drop STATE.json ENVIRONMENT        the owner deletes an environment (staging, after its test)

env: as drive.py (DOMAIN, CA, ADMIN_EMAIL, ADMIN_PASSWORD_FILE). REGISTRY.json holds tokens; it is
written 0600, stays on the runner and is not part of the artifact. No token is printed.
"""

import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import drive  # noqa: E402 - the gate's own client, beside this file

HOST = drive.CONSOLE.removeprefix("https://")


def write_secret(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)


def owner(state):
    password = open(os.environ["ADMIN_PASSWORD_FILE"]).read().strip()
    return drive.sign_in(os.environ["ADMIN_EMAIL"], password, state["totp_secret"])


def prepare(state_path, out_path):
    state = json.load(open(state_path))
    me = owner(state)
    workspace = state["workspace"]
    project = me.call("POST", f"/v1/workspaces/{workspace}/projects", {"name": "Registry"})
    envs = me.call("GET", f"/v1/projects/{project['id']}/environments")["data"]
    env = next(e for e in envs if e["kind"] == "production")
    # The app's sandbox reaches its database through the Postgres router (ports.sh).
    me.call("POST", f"/v1/environments/{env['id']}/database")
    drive.wait(
        "database",
        lambda: me.call("GET", f"/v1/environments/{env['id']}/database")["status"] == "ready",
    )

    def token(ws, name, scopes, project_id=None):
        body = {"name": name, "scopes": scopes, "project_id": project_id, "expires_in_days": 1}
        return me.call("POST", f"/v1/workspaces/{ws}/tokens", body)["token"]

    # Where the deploy action sends a push with `environment: staging`, made in the console as a user does.
    staging = me.call("POST", f"/v1/projects/{project['id']}/environments", {"name": "staging"})
    other_ws = me.call("POST", "/v1/workspaces", {"name": "Other"})
    other_project = me.call("POST", f"/v1/workspaces/{other_ws['id']}/projects", {"name": "Elsewhere"})
    write_secret(
        out_path,
        {
            "workspace": workspace,
            "project": project["id"],
            "ref": project["ref"],
            "environment": env["id"],
            "app": f"https://web-{project['ref']}.apps.{drive.DOMAIN}",
            "other_ref": other_project["ref"],
            "staging": staging["id"],
            # The deploy action's token (usage.md): it also deletes a pull request's preview. Not among
            # `tokens`, which are all tried as attackers too.
            "action_token": token(
                workspace,
                "deploy action",
                ["deployments:write", "deployments:read", "projects:read", "projects:write"],
                project["id"],
            ),
            "tokens": {
                # What `oxa deploy` uses: may deploy this project only.
                "deploy": token(
                    workspace, "registry deploy", ["deployments:write", "deployments:read", "projects:read"], project["id"]
                ),
                # The attackers.
                "read-only": token(workspace, "registry read", ["deployments:read", "projects:read"]),
                "pinned to another project": token(workspace, "site only", ["deployments:write"], state["project"]),
                "another workspace": token(other_ws["id"], "other workspace", ["deployments:write"]),
            },
        },
    )
    print(f"project {project['ref']} with a database and a staging environment; five tokens; a second workspace")


def ask(url, headers=None, method="GET"):
    req = urllib.request.Request(url, method=method, headers=headers or {})
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=drive.tls()))
    try:
        with opener.open(req, timeout=30) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as error:
        return error.code, error.read(), dict(error.headers)


def granted(raw):
    """The actions a registry token grants (its claims, not checked here: the registry checks them)."""
    claims = json.loads(raw)["token"].split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4)))
    return sorted({a for entry in claims.get("access", []) for a in entry.get("actions", [])})


def token_service(repository, actions, secret=None):
    query = urllib.parse.urlencode({"service": HOST, "scope": f"repository:{repository}:{actions}"})
    headers = {}
    if secret is not None:
        headers["Authorization"] = "Basic " + base64.b64encode(f"oxa:{secret}".encode()).decode()
    return ask(f"https://{HOST}/v1/registry/token?{query}", headers)


def refusals(reg_path, out_path):
    """Each case is one attempt to push to the project's repository; `refused` must be true."""
    reg = json.load(open(reg_path))
    target = f"{reg['ref']}/web"
    cases = []

    status, _, headers = ask(f"https://{HOST}/v2/")
    cases.append(
        {
            "who": "nobody",
            "tried": "GET /v2/ without a token",
            "answer": f"{status} {headers.get('Www-Authenticate', headers.get('WWW-Authenticate', ''))[:60]}",
            "refused": status == 401,
        }
    )
    status, raw, _ = token_service(target, "pull,push")
    cases.append(
        {"who": "nobody", "tried": "token service, push scope, no password", "answer": str(status), "refused": status == 401}
    )
    status, _, _ = ask(f"https://{HOST}/v2/{target}/blobs/uploads/", method="POST")
    cases.append(
        {"who": "nobody", "tried": "POST /v2/<repo>/blobs/uploads/ without a token", "answer": str(status), "refused": status == 401}
    )
    for who, secret in reg["tokens"].items():
        if who == "deploy":
            continue
        status, raw, _ = token_service(target, "pull,push", secret)
        actions = granted(raw) if status == 200 else []
        cases.append(
            {
                "who": who,
                "tried": "token service, push scope on the project",
                "answer": f"{status} granted {','.join(actions) or 'nothing'}",
                "refused": "push" not in actions,
            }
        )
    # A token of another workspace may push to its own project: the registry token it gets there must not
    # open this project's repository.
    status, raw, _ = token_service(f"{reg['other_ref']}/web", "pull,push", reg["tokens"]["another workspace"])
    own = json.loads(raw)["token"] if status == 200 else ""
    up, _, _ = ask(f"https://{HOST}/v2/{target}/blobs/uploads/", {"Authorization": f"Bearer {own}"}, "POST")
    cases.append(
        {
            "who": "another workspace",
            "tried": "its own project's push token, used on this project's repository",
            "answer": f"own scope {status}, upload {up}",
            "refused": up in (401, 403),
        }
    )
    # The deploy token is the control: it may push.
    status, raw, _ = token_service(target, "pull,push", reg["tokens"]["deploy"])
    actions = granted(raw) if status == 200 else []
    cases.append(
        {
            "who": "the project's deploy token (control)",
            "tried": "token service, push scope on the project",
            "answer": f"{status} granted {','.join(actions) or 'nothing'}",
            "refused": "push" not in actions,
        }
    )
    with open(out_path, "w") as f:
        json.dump(cases, f, indent=1)
    for c in cases:
        print(f"{'refused' if c['refused'] else 'ALLOWED'}  {c['who']}: {c['tried']} -> {c['answer']}")
    *attacks, control = cases
    bad = [c for c in attacks if not c["refused"]] + ([control] if control["refused"] else [])
    if bad:
        sys.exit(f"{len(bad)} case(s) answered wrongly")


def client(reg):
    return drive.Client(token=reg["tokens"]["deploy"])


def images(reg_path, deployment):
    reg = json.load(open(reg_path))
    d = client(reg).call("GET", f"/v1/deployments/{deployment}")
    # `oxa deploy --build local` creates the deployment from the images it pushed: each service's
    # build names its image (name@sha256:...).
    print(json.dumps({b["service_name"]: b["image"] for b in d.get("builds") or [] if b.get("image")}))


def wait_ready(reg_path, deployment):
    reg = json.load(open(reg_path))
    c = client(reg)

    def done():
        d = c.call("GET", f"/v1/deployments/{deployment}")
        return d["status"] if d["status"] in ("ready", "failed", "canceled") else None

    status = drive.wait("deployment", done, seconds=900)
    print(f"deployment {status}")
    if status != "ready":
        # Why, as the console would show it (no secrets in a deployment's answer).
        d = c.call("GET", f"/v1/deployments/{deployment}")
        keep = ("status", "status_message", "status_detail", "builds", "migrations", "release_command")
        print(json.dumps({k: d.get(k) for k in keep}, indent=1)[:4000])
        sys.exit(1)


def approve(state_path, reg_path, deployment):
    reg = json.load(open(reg_path))
    me = owner(json.load(open(state_path)))
    d = me.call("GET", f"/v1/deployments/{deployment}")
    if d["status"] != "awaiting_approval":
        print(json.dumps({"test": "a token's deployment to production waits for a human", "ok": False,
                          "status": d["status"]}))
        sys.exit(1)
    # The token that deployed cannot approve its own deployment (humans only).
    by_token = client(reg).call("POST", f"/v1/approvals/{d['approval_id']}/approve", {},
                                expect=(200, 401, 403, 404, 409, 422))
    me.call("POST", f"/v1/approvals/{d['approval_id']}/approve", {})
    print(json.dumps({"test": "a token's deployment to production waits for a human; the token cannot approve it",
                      "ok": by_token is None or by_token.get("status") != "approved"}))
    sys.exit(0)


def drop(state_path, environment):
    owner(json.load(open(state_path))).call("DELETE", f"/v1/environments/{environment}")


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "prepare":
        prepare(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 4 and sys.argv[1] == "refusals":
        refusals(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 4 and sys.argv[1] == "images":
        images(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 4 and sys.argv[1] == "wait":
        wait_ready(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 4 and sys.argv[1] == "drop":
        drop(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 5 and sys.argv[1] == "approve":
        approve(sys.argv[2], sys.argv[3], sys.argv[4])
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
