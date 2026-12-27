#!/usr/bin/env python3
"""Answers as GitHub does where the newest release is, for a console that asks (new-version.sh).

    latest.py PORT VERSION_FILE ASKED.jsonl
    latest.py said ASKED.jsonl TIMES WORD…     whether it was asked so often, and none of the words was told

/releases/latest leads to /releases/tag/v<what stands in VERSION_FILE>, with the whole address, as GitHub writes it. It
listens on the runner's loopback, which the machine reaches as 10.0.2.2, and without TLS: the console trusts the web's
certificates alone, and a test has none of them. Every question is written down whole, because it may say nothing about
the server that asks.
"""
import http.server
import json
import sys

# What every request has. Anything else would be something that the server tells.
PLAIN = {"host", "user-agent", "accept", "accept-encoding", "connection"}


def serve(port, version_file, asked):
    class Latest(http.server.BaseHTTPRequestHandler):
        def answer(self):
            with open(asked, "a") as f:
                f.write(json.dumps({"method": self.command, "path": self.path, "headers": self.headers.items()}) + "\n")
            found = self.path == "/releases/latest"
            self.send_response(302 if found else 404)
            if found:
                with open(version_file) as f:
                    self.send_header("Location", f"http://{self.headers['Host']}/releases/tag/v{f.read().strip()}")
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_GET = do_HEAD = do_POST = answer

    http.server.ThreadingHTTPServer(("127.0.0.1", int(port)), Latest).serve_forever()


def said(asked, times, *words):
    with open(asked) as f:
        questions = [json.loads(line) for line in f]
    wrong = [] if len(questions) == int(times) else [f"asked {len(questions)} times"]
    for q in questions:
        if (q["method"], q["path"]) != ("HEAD", "/releases/latest"):
            wrong.append(f"{q['method']} {q['path']}")
        wrong += [f"the header {name}" for name, _ in q["headers"] if name.lower() not in PLAIN]
        wrong += [f"{name}: {value}" for name, value in q["headers"] for word in words if word and word in value]
    print("; ".join(wrong) or f"{len(questions)} times: {json.dumps(questions[-1:])}")
    return not wrong


if __name__ == "__main__":
    if sys.argv[1:2] == ["said"] and len(sys.argv) > 3:
        sys.exit(0 if said(*sys.argv[2:]) else 1)
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    serve(*sys.argv[1:])
