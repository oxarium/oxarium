#!/usr/bin/env python3
"""Draws the README's two charts from measured results and its diagram, as SVG for GitHub's light and dark pages.

  charts.py platforms OUT_DIR RESULT.json...    results of tests/compare/measure.sh
  charts.py server OUT_DIR RESULT.json          result.json of tests/one-server
  charts.py diagram OUT_DIR                     what runs on a server and who talks to whom
"""
import json
import os
import re
import statistics
import sys
from html import escape

from report import NAMES, added

FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI','Noto Sans',Helvetica,Arial,sans-serif"
MODES = {
    "light": {"ink": "#1f2328", "soft": "#59636e", "ours": "#c65129", "yours": "#1f6fb2",
              "other": "#afb8c1", "system": "#818b98", "free": "#dfe4e9",
              "ground": "#f6f8fa", "card": "#ffffff", "edge": "#d1d9e0"},
    "dark": {"ink": "#f0f6fc", "soft": "#9198a1", "ours": "#e0744f", "yours": "#4a9be0",
             "other": "#4b535d", "system": "#656c76", "free": "#2f363e",
             "ground": "#151b23", "card": "#212830", "edge": "#3d444d"},
}
WIDTH = 760


# Helvetica's widths in thousandths of the size; the system fonts are close to it.
WIDTHS = {c: w for w, cs in ((222, "ijl"), (278, " .,ftI"), (333, "r()-"), (500, "ckvxyzsJ"), (722, "wCDHNRU"),
                             (667, "ABEKPSVXY"), (778, "GOQ"), (833, "mM"), (944, "W")) for c in cs}


def width_of(text, size):
    return size * sum(WIDTHS.get(c, 556) for c in text) / 1000


def readable_on(fill):
    """White or near-black, whichever stands out more on the colour."""
    def light(hexa):
        parts = [int(hexa[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b + 0.05
    return "#ffffff" if 1.05 / light(fill) >= light(fill) / light("#0b0b0b") else "#0b0b0b"


def text(x, y, words, size, fill, weight=400, anchor="start"):
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" font-weight="{weight}" fill="{fill}" '
            f'text-anchor="{anchor}">{escape(words)}</text>')


def picture(height, title, describe, body):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height}" width="{WIDTH}" height="{height}" '
            f'role="img" aria-labelledby="t d" font-family="{FONT}">\n<title id="t">{escape(title)}</title>\n'
            f'<desc id="d">{escape(describe)}</desc>\n' + "\n".join(body) + "\n</svg>\n")


def heading(c, title, subtitle):
    return [text(0, 18, title, 16, c["ink"], 600), text(0, 40, subtitle, 13, c["soft"])]


def bars(c, title, subtitle, rows, unit):
    """One bar per row (name, value, is it ours): square at the baseline, round at its end, its value beside it."""
    left, top, step, thick, room = 178, 60, 34, 20, 78
    scale = (WIDTH - left - room) / max(v for _, v, _ in rows)
    body = heading(c, title, subtitle)
    for i, (name, value, ours) in enumerate(rows):
        y, w = top + i * step, max(value * scale, 5)
        body.append(text(left - 12, y + 15, name, 14, c["ink"], 600 if ours else 400, "end"))
        body.append(f'<path d="M{left} {y}h{w - 4:.1f}a4 4 0 0 1 4 4v{thick - 8}a4 4 0 0 1 -4 4h-{w - 4:.1f}z" '
                    f'fill="{c["ours"] if ours else c["other"]}"/>')
        body.append(text(left + w + 8, y + 15, f"{value:,.0f} {unit}", 14, c["ink"], 600 if ours else 400))
    says = "; ".join(f"{name}: {value:,.0f} {unit}" for name, value, _ in rows)
    return picture(top + step * len(rows) - 8, title, says, body)


def split(c, title, subtitle, parts, unit):
    """One bar for the whole, a block per part (name, value, colour), the value inside and the names below."""
    top, thick, gap = 58, 28, 2
    whole = sum(v for _, v, _ in parts)
    scale = (WIDTH - gap * (len(parts) - 1)) / whole
    body, x, legend = heading(c, title, subtitle), 0.0, 0.0
    for name, value, colour in parts:
        w, label = value * scale, f"{value:,.0f} {unit}"
        body.append(f'<rect x="{x:.1f}" y="{top}" width="{w:.1f}" height="{thick}" rx="4" fill="{c[colour]}"/>')
        fits = width_of(label, 13) + 16 <= w
        if fits:
            body.append(text(x + 8, top + 19, label, 13, readable_on(c[colour]), 600))
        said = name if fits else f"{name}, {label}"
        body.append(f'<rect x="{legend:.1f}" y="{top + 46}" width="10" height="10" rx="2" fill="{c[colour]}"/>')
        body.append(text(legend + 16, top + 55, said, 13, c["soft"]))
        legend += 16 + width_of(said, 13) + 24
        x += w + gap
    return picture(top + 66, title, "; ".join(f"{n}: {v:,.0f} {unit}" for n, v, _ in parts), body)


def write(out, name, draw):
    for mode, colours in MODES.items():
        with open(os.path.join(out, f"{name}-{mode}.svg"), "w") as f:
            f.write(draw(colours))


def platforms(out, paths):
    results = {}
    for path in paths:
        with open(path) as f:
            r = json.load(f)
        results.setdefault(r["platform"], []).append(added(r)["memory"])
    rows = sorted((statistics.median(v), p) for p, v in results.items())
    write(out, "memory-platforms", lambda c: bars(
        c, "Memory a platform takes before anybody uses it",
        "Installed with its defaults on a fresh 4 GB Debian 13 machine, restarted and left alone",
        [(NAMES[p], v, p == "oxarium") for v, p in rows], "MiB"))


def server(out, path):
    with open(path) as f:
        r = json.load(f)
    phase = r["phases"]["normal"]
    mean = {k: v["mean"] for k, v in phase["mib"].items()}
    ours = mean["total"] + mean.get("storage", 0)   # its backup storage is counted beside the total
    yours = mean["user_app"] + mean["user_database"]
    free = phase["mem_available_min_mib"]
    whole = int(re.search(r"MemTotal:\s+(\d+) kB", r["machine"])[1]) / 1024
    write(out, "server-1gb", lambda c: split(
        c, "A 1 GB server in use",
        "A website that reads Postgres on every page, with sign-in and analytics, 35 requests a minute",
        [("Oxarium", ours, "ours"), ("the website and its databases", yours, "yours"),
         ("Linux, sandboxes", whole - ours - yours - free, "system"), ("free", free, "free")], "MiB"))


def card(c, x, y, w, h, whose, title, says):
    """A part of the server: whose it is (the charts' colours), its name and what it does; a low one on one line."""
    beside = h < 50
    line = y + (h / 2 + 5 if beside else 24)
    return [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{c["card"]}" stroke="{c["edge"]}"/>',
            f'<rect x="{x + 16}" y="{line - 10:.1f}" width="10" height="10" rx="2" fill="{c[whose]}"/>',
            text(x + 34, line, title, 14, c["ink"], 600),
            text(x + 34 + (width_of(title, 14) * 1.1 + 14 if beside else 0), line + (0 if beside else 20), says, 13, c["soft"])]


def arrow(c, x, top, bottom):
    return (f'<path d="M{x} {top}V{bottom - 7}" stroke="{c["system"]}" stroke-width="1.5" fill="none"/>'
            f'<path d="M{x - 4.5} {bottom - 8}h9l-4.5 7z" fill="{c["system"]}"/>')


def outside(c, x, y, w, title):
    """Something that is not on the server."""
    return [f'<rect x="{x}" y="{y}" width="{w}" height="32" rx="16" fill="none" stroke="{c["edge"]}"/>',
            text(x + w / 2, y + 21, title, 13, c["ink"], 400, "middle")]


def server_parts(c):
    body = [f'<rect x="0.5" y="56.5" width="{WIDTH - 1}" height="386" rx="10" fill="{c["ground"]}" stroke="{c["edge"]}"/>',
            text(20, 81, "Your server", 13, c["ink"], 600)]
    for x, whose, name in ((588, "ours", "Oxarium"), (676, "yours", "yours")):
        body += [f'<rect x="{x}" y="71" width="10" height="10" rx="2" fill="{c[whose]}"/>', text(x + 16, 81, name, 13, c["soft"])]
    body += outside(c, 100, 0.5, 190, "Visitors") + outside(c, 460, 0.5, 210, "You, your CI, AI agents")
    body += card(c, 20, 96, 720, 42, "ours", "HTTP router", "TLS and certificates, HTTP/2, WebSockets; wakes a sleeping app")
    body += card(c, 20, 160, 350, 60, "yours", "Your apps", "each in a gVisor sandbox of its own")
    body += card(c, 390, 160, 350, 60, "ours", "Control plane", "console, API, sign-in, payments, analytics")
    body += card(c, 20, 242, 470, 60, "ours", "Postgres router", "pools connections; wakes a sleeping database")
    body += card(c, 510, 242, 230, 60, "ours", "Its own Postgres", "accounts, projects, settings")
    body += card(c, 20, 324, 720, 42, "yours", "Your databases", "a Postgres 18 for each environment, previews too")
    body += card(c, 200, 388, 540, 42, "ours", "Node agent", "starts, stops and limits apps, databases and both routers")
    body += outside(c, 20, 465, 330, "Your S3 bucket, once you set one: backups, WAL")
    for x, top, bottom in ((195, 33, 95), (565, 33, 95), (195, 138, 159), (565, 138, 159), (195, 220, 241), (440, 220, 241),
                           (625, 220, 241), (195, 302, 323), (110, 366, 464)):
        body.append(arrow(c, x, top, bottom))
    return picture(498, "What runs on an Oxarium server",
                   "Visitors, you, your CI and AI agents reach the HTTP router. It passes requests to your apps, each in a gVisor "
                   "sandbox, and to the control plane, which has a Postgres of its own. Both reach your databases, one for each "
                   "environment, through the Postgres router. Backups and the write-ahead log go to your S3 bucket, or stay on the "
                   "server until you set one. The node agent starts, stops and limits apps, databases and routers.", body)


if __name__ == "__main__":
    command, given = sys.argv[1:2], sys.argv[2:]
    if command == ["platforms"] and len(given) > 1:
        platforms(given[0], given[1:])
    elif command == ["server"] and len(given) == 2:
        server(*given)
    elif command == ["diagram"] and len(given) == 1:
        write(given[0], "how-it-works", server_parts)
    else:
        sys.exit(__doc__)
