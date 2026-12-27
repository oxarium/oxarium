#!/usr/bin/env python3
"""The line of `parts` as the outputs of the workflow `next`: `ids`, `machines`, what is tried on which machine, and
`recover`, the releases that a server is lost and brought back from (start.sh).

    parts.py [LINE]     LINE in place of the one in the file beside this
"""
import json
import os
import re
import sys

RUNS = ("backend", "node", "router", "http_router", "dashboard", "cli")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(-rc\.[0-9]+(\.[0-9]+)?)?")


def read(line):
    parts = dict(word.split("=", 1) for word in line.split())
    always, sometimes = {*RUNS, "from", "version"}, {"only", "catalogue", "quiet", "rounds"}
    if "published" in parts:  # a version that is out, in place of all runs
        always, sometimes = {"from", "published"}, {"only", "quiet"}
    if set(parts) - always - sometimes or not always <= set(parts):
        raise ValueError(f"the line has {', '.join(sorted(always))}, and where they are wanted {', '.join(sorted(sometimes))}")
    parts.setdefault("version", parts.get("published"))
    wrong = [r for r in RUNS if r in parts and not re.fullmatch("[0-9]{1,20}", parts[r])]
    wrong += [v for v in [parts["version"], *parts["from"].split(",")] if not VERSION.fullmatch(v)]
    wrong += [n for n in [parts.get("quiet", "0"), parts.get("rounds", "5")] if not re.fullmatch("[0-9]{1,4}", n)]
    wrong += [c for c in [parts.get("catalogue", "main")] if not re.fullmatch("[A-Za-z0-9._/-]+", c)]
    if wrong:
        raise ValueError(f"no run id, version, branch or number: {', '.join(wrong)}")
    return parts


def before_rc4(version):
    """A server of these has no database without a bucket, and their router has faults that `recover` knows."""
    return re.match(r"0\.1\.0-rc\.[23](\.|$)", version) is not None


def machines(parts):
    """The first release goes the whole way: up, back with apps on the server, and up again, measured. The others go up."""
    out = []
    for n, version in enumerate(parts["from"].split(",")):
        if before_rc4(version):
            continue
        whole = n == 0
        out.append({"name": f"upgrade-{version}", "script": "upgrade", "from": version, "way": "whole" if whole else "up",
                    "memory": "2048", "disk": "20", "quiet": parts.get("quiet", "240") if whole else "0"})
    if "published" not in parts:  # these need the parts themselves
        # From a release that has nothing of it yet, as every server is once.
        out.append({"name": "new-version", "script": "new-version", "from": parts["from"].split(",")[0], "way": "",
                    "memory": "2048", "disk": "20", "quiet": "0"})
        out.append({"name": "commands", "script": "commands", "from": "", "way": "", "memory": "4096", "disk": "40", "quiet": "0"})
        for gb in (1, 2):
            out.append({"name": f"numbers-{gb}gb", "script": "numbers", "from": parts["from"].split(",")[0], "way": "",
                        "memory": str(gb * 1024), "disk": "20", "quiet": "0"})
    if only := [word for word in parts.get("only", "").split(",") if word]:
        out = [m for m in out if m["script"] in only or m["name"] in only]
    if not out:
        raise ValueError(f"nothing is called {parts['only']}")
    return out


def main(words):
    line = words[0].strip() if words else ""
    if not line:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "parts")) as f:
            (line,) = [text.strip() for text in f if text.strip() and not text.startswith("#")]
    try:
        parts = read(line)
        found = machines(parts)
    except ValueError as error:
        sys.exit(f"::error::{error}")
    print("ids=" + json.dumps(parts))
    print("machines=" + json.dumps(found))
    newest, *older = parts["from"].split(",")
    print("recover=" + " ".join([newest, *filter(before_rc4, older)]))


if __name__ == "__main__":
    main(sys.argv[1:])
