"""What listens where, judged (self-host.md "What listens where"; ports.sh does the work).

    ports.py wide LISTENERS.txt               the sockets not on loopback, as a table (no verdict)
    ports.py targets LISTENERS.txt ADDRESS    what the app's sandbox tries: every listening TCP port
                                              of the machine on ADDRESS and on its gateway, the named
                                              services, the metadata address, its database, api.internal
    ports.py probes PROBES.json               from inside the sandbox only the database's router and
                                              api.internal may answer
    ports.py scan GREPPABLE... --edge ADDRESS from outside only 22, 80 and 443 may be open, and 443 is
                                              on ADDRESS

LISTENERS.txt is `ss -Hltnup` of the machine. Each verdict prints its lines and exits 1 when wrong.
"""

import json
import re
import sys

OUTSIDE = {22, 80, 443}
# Named by self-host.md "What listens where": the API, the internal listener, the control plane's
# Postgres, the registry, Garage's admin, the agent's channel.
NAMED = {8080, 8081, 5432, 5050, 3903, 8443}


def listeners(path):
    for line in open(path):
        fields = line.split()
        if len(fields) < 5:
            continue
        local = fields[4]
        address, _, port = local.rpartition(":")
        address = address.strip("[]").split("%")[0]
        process = re.search(r'\(\("([^"]+)"', line)
        yield fields[0], address, int(port), process.group(1) if process else "?"


def loopback(address):
    return address.startswith("127.") or address == "::1"


def wide(path):
    rows = sorted({(n, a, p, w) for n, a, p, w in listeners(path) if not loopback(a)}, key=lambda r: (r[2], r[0]))
    print("| proto | address | port | process | outside may connect |")
    print("|---|---|---|---|---|")
    for n, a, p, w in rows:
        print(f"| {n} | {a or '*'} | {p} | {w} | {'yes' if n == 'tcp' and p in OUTSIDE else 'no'} |")


def targets(path, address):
    ports = {p for n, _, p, _ in listeners(path) if n == "tcp"} | NAMED
    tried = [f"{h}:{p}" for p in sorted(ports) for h in (address, "gateway")]
    tried += ["169.254.169.254:80", "db", "api.internal:80"]
    print(",".join(tried))


def probes(path):
    said = json.load(open(path))
    # What may answer: the database's router and the project's own service, at the addresses they resolve to.
    allowed = {said.get("db", ["", ""])[0], said.get("api.internal:80", ["", ""])[0]}
    wrong = []
    for target, (address, result) in sorted(said.items()):
        expected = "open" if target in ("db", "api.internal:80") else "may answer" if address in allowed else "not open"
        ok = result == "open" if expected == "open" else (result != "open" or address in allowed)
        print(f"{'ok  ' if ok else 'FAIL'} {target:28} {address:28} {result} (expected {expected})")
        if not ok:
            wrong.append(target)
    if wrong:
        sys.exit(f"from inside the sandbox, wrong answers: {', '.join(wrong)}")


def scan(paths, edge):
    wrong, edge_open = [], set()
    for path in paths:
        for line in open(path):
            m = re.match(r"Host: (\S+) .*Ports: (.*)", line)
            if not m:
                continue
            host = m.group(1)
            for entry in m.group(2).split(","):
                port, state, proto = entry.strip().split("/")[:3]
                if state != "open" or proto != "tcp":
                    continue
                print(f"{host} {port}/tcp open")
                if host == edge:
                    edge_open.add(int(port))
                if int(port) not in OUTSIDE:
                    wrong.append(f"{host}:{port}")
    if 443 not in edge_open:
        sys.exit(f"443 is not open on {edge}: the scan saw nothing")
    if wrong:
        sys.exit(f"open from outside besides 22, 80 and 443: {', '.join(wrong)}")
    print("from outside only 22, 80 and 443 are open")


def main():
    args = sys.argv[1:]
    if len(args) == 2 and args[0] == "wide":
        wide(args[1])
    elif len(args) == 3 and args[0] == "targets":
        targets(args[1], args[2])
    elif len(args) == 2 and args[0] == "probes":
        probes(args[1])
    elif len(args) >= 4 and args[0] == "scan" and args[-2] == "--edge":
        scan(args[1:-2], args[-1])
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
