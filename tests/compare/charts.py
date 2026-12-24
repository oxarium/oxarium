#!/usr/bin/env python3
"""Draws the README's two charts from measured results, as SVG for GitHub's light and dark pages.

  charts.py platforms OUT_DIR RESULT.json...    results of tests/compare/measure.sh
  charts.py server OUT_DIR RESULT.json          result.json of tests/one-server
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
              "other": "#afb8c1", "system": "#818b98", "free": "#dfe4e9"},
    "dark": {"ink": "#f0f6fc", "soft": "#9198a1", "ours": "#e0744f", "yours": "#4a9be0",
             "other": "#4b535d", "system": "#656c76", "free": "#2f363e"},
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
        "Installed with its defaults on a fresh 4 GB Debian 13 machine, left alone for 20 minutes",
        [(NAMES[p], v, p == "oxarium") for v, p in rows], "MiB"))


def server(out, path):
    with open(path) as f:
        r = json.load(f)
    phase = r["phases"]["normal"]
    mean = {k: v["mean"] for k, v in phase["mib"].items()}
    ours = mean["total"]
    yours = mean["user_app"] + mean["user_database"]
    free = phase["mem_available_min_mib"]
    whole = int(re.search(r"MemTotal:\s+(\d+) kB", r["machine"])[1]) / 1024
    write(out, "server-1gb", lambda c: split(
        c, "A 1 GB server in use",
        "A website that reads Postgres on every page, with sign-in and analytics, 35 requests a minute",
        [("Oxarium", ours, "ours"), ("the website and its databases", yours, "yours"),
         ("Linux, sandboxes, backup store", whole - ours - yours - free, "system"), ("free", free, "free")], "MiB"))


if __name__ == "__main__":
    if len(sys.argv) < 4 or sys.argv[1] not in ("platforms", "server"):
        sys.exit(__doc__)
    if sys.argv[1] == "platforms":
        platforms(sys.argv[2], sys.argv[3:])
    else:
        server(sys.argv[2], sys.argv[3])
