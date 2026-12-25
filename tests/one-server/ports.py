"""What listens where, judged (self-host.md "What listens where"; ports.sh does the work).

    ports.py wide LISTENERS.txt [GREPPABLE...]  the sockets not on loopback, as a table with what the
                                              scans saw of them (no verdict)
    ports.py udp-ports LISTENERS.txt          the UDP ports on wide addresses, for nmap -sU -p
    ports.py udp LISTENERS.txt GREPPABLE...   from outside no UDP port of ours may be open
    ports.py targets LISTENERS.txt ADDRESS    what the app's sandbox tries: every listening TCP port
                                              of the machine on ADDRESS and on its gateway, the named
                                              services, the metadata address, its database, web.internal
    ports.py probes PROBES.json EDGE          from inside the sandbox the machine's 80 and 443 on EDGE
                                              answer, as they do to everybody (a project's API, the
                                              sign-in hosts and the console are there), the database's
                                              router and web.internal; nothing else
    ports.py scan GREPPABLE... --edge ADDRESS from outside only 22, 80 and 443 may be open, and 443 is
                                              on ADDRESS

LISTENERS.txt is `ss -Hltnup` of the machine, GREPPABLE nmap's -oG. Each verdict prints its lines and
exits 1 when wrong.
"""

import json
import re
import sys

OUTSIDE = {22, 80, 443}
# Named by self-host.md "What listens where": the API, the internal listener, the control plane's
# Postgres, the registry, Garage's admin, the agent's channel.
NAMED = {8080, 8081, 5432, 5050, 3903, 8443, 8444, 7433}
# What the machine brings without Oxarium: ssh, the DHCP client, a time client, the stub resolver.
MACHINE = {"sshd", "sshd-session", "dhclient", "dhcpcd", "systemd-network", "systemd-networkd",
           "chronyd", "systemd-timesyn", "systemd-timesyncd", "ntpd", "systemd-resolve"}


def whose(proto, port, process):
    return "the machine" if process in MACHINE or (proto == "tcp" and port == 22) else "Oxarium"


def seen(paths):
    """(proto, port) -> the states the scans saw, over all addresses."""
    states = {}
    for path in paths:
        for line in open(path):
            m = re.match(r"Host: (\S+) .*Ports: (.*)", line)
            if not m:
                continue
            for entry in m.group(2).split(","):
                parts = entry.strip().split("/")
                if len(parts) >= 3 and parts[0].isdigit():
                    states.setdefault((parts[2], int(parts[0])), set()).add(parts[1])
    return states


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


def wide(path, scans):
    rows = sorted({(n, a, p, w) for n, a, p, w in listeners(path) if not loopback(a)}, key=lambda r: (r[2], r[0]))
    states = seen(scans)
    print("| proto | address | port | process | whose | seen from outside |")
    print("|---|---|---|---|---|---|")
    for n, a, p, w in rows:
        saw = ", ".join(sorted(states.get((n, p), set()))) or ("not open" if n == "tcp" else "not scanned")
        print(f"| {n} | {a or '*'} | {p} | {w} | {whose(n, p, w)} | {saw.replace('|', '\\|')} |")


def udp_ports(path):
    print(",".join(str(p) for p in sorted({p for n, a, p, _ in listeners(path) if n == "udp" and not loopback(a)})))


def udp(path, scans):
    states = seen(scans)
    wrong = []
    for n, a, p, w in sorted({r for r in listeners(path) if r[0] == "udp" and not loopback(r[1])}, key=lambda r: r[2]):
        saw = states.get(("udp", p), set())
        ours = whose(n, p, w) == "Oxarium"
        bad = ours and "open" in saw
        print(f"{'FAIL' if bad else 'ok  '} udp {a or '*'}:{p} {w} ({whose(n, p, w)}): {', '.join(sorted(saw)) or 'not seen'}")
        if bad:
            wrong.append(f"{p}/udp")
    if wrong:
        sys.exit(f"UDP of ours open from outside: {', '.join(wrong)}")


def targets(path, address):
    ports = {p for n, _, p, _ in listeners(path) if n == "tcp"} | NAMED
    tried = [f"{h}:{p}" for p in sorted(ports) for h in (address, "gateway")]
    tried += ["169.254.169.254:80", "db", "web.internal:80"]
    print(",".join(tried))


def probes(path, edge):
    said = json.load(open(path))
    needed = {"db", "web.internal:80", f"{edge}:80", f"{edge}:443"}
    if missing := needed - said.keys():
        sys.exit(f"the sandbox did not try {', '.join(sorted(missing))}")
    # What may answer: the database's router and the project's own service, at the addresses they resolve to.
    allowed = {said.get("db", ["", ""])[0], said.get("web.internal:80", ["", ""])[0]}
    wrong = []
    for target, (address, result) in sorted(said.items()):
        expected = "open" if target in needed else "may answer" if address in allowed else "not open"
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
    if len(args) >= 2 and args[0] == "wide":
        wide(args[1], args[2:])
    elif len(args) == 2 and args[0] == "udp-ports":
        udp_ports(args[1])
    elif len(args) >= 3 and args[0] == "udp":
        udp(args[1], args[2:])
    elif len(args) == 3 and args[0] == "targets":
        targets(args[1], args[2])
    elif len(args) == 3 and args[0] == "probes":
        probes(args[1], args[2])
    elif len(args) >= 4 and args[0] == "scan" and args[-2] == "--edge":
        scan(args[1:-2], args[-1])
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
