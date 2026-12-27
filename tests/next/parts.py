#!/usr/bin/env python3
"""The line of `parts` as the two outputs of the workflow `next`: `ids`, and `machines`, what is tried on which machine.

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
    known = {*RUNS, "from", "version", "only"}
    if set(parts) - known or not {*RUNS, "from", "version"} <= set(parts):
        raise ValueError(f"the line has {', '.join(sorted(known - {'only'}))}, and only= where not all of it is wanted")
    wrong = [r for r in RUNS if not re.fullmatch("[0-9]{1,20}", parts[r])]
    wrong += [v for v in [parts["version"], *parts["from"].split(",")] if not VERSION.fullmatch(v)]
    if wrong:
        raise ValueError(f"no run id, or no version: {', '.join(wrong)}")
    return parts


def machines(parts):
    """The first release goes the whole way: up, back with apps on the server, and up again, measured. The others go up."""
    out = []
    for n, version in enumerate(parts["from"].split(",")):
        whole = n == 0
        out.append({"name": f"upgrade-{version}", "script": "upgrade", "from": version, "way": "whole" if whole else "up",
                    "memory": "2048" if whole else "1024", "disk": "20", "quiet": "240" if whole else "0"})
    out.append({"name": "commands", "script": "commands", "from": "", "way": "", "memory": "4096", "disk": "40", "quiet": "0"})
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


if __name__ == "__main__":
    main(sys.argv[1:])
