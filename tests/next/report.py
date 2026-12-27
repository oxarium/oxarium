#!/usr/bin/env python3
"""What upgrade.sh and commands.sh have found, in Markdown.

    report.py DIR     reads DIR/results.jsonl and, if they are there, DIR/rounds.jsonl; exit 1 when something was wrong
"""
import json
import os
import sys

MORE_MIB, WORSE = 3, 0.05  # what somebody has to be told of


def lines(path):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return [json.loads(line) for line in f]


def tests(rows):
    print("| | What | Seen |\n| --- | --- | --- |")
    for r in rows:
        seen = {k: v for k, v in r.items() if k not in ("test", "ok") and v not in (None, "", [], {})}
        said = "; ".join(f"{k.replace('_', ' ')} {v if isinstance(v, (int, float, str)) else json.dumps(v, ensure_ascii=False)}" for k, v in seen.items())
        said = " ".join(said.replace("|", "\\|").replace("<", "&lt;").split())
        print(f"| {'ok' if r['ok'] else '**FAIL**'} | {r['test'].replace('|', chr(92) + '|')} | {said[:900]} |")
    print()


def pairs(rounds):
    """A round on the release before, and the one on this build that follows it."""
    return [(rounds[i], rounds[i + 1]) for i in range(0, len(rounds) - 1, 2)]


def memory(both):
    print("### Memory at rest after a restart, MiB\n")
    print("| |" + "".join(f" {a['round']} | {b['round']} | |" for a, b in both) + "\n| --- |" + " ---: | ---: | ---: |" * len(both))
    groups = [g for g in both[0][0]["memory_mib"]]
    groups += sorted({g for pair in both for r in pair for g in r["memory_mib"]} - set(groups))
    for group in groups:
        cells = []
        for a, b in both:
            old, new = a["memory_mib"].get(group, 0), b["memory_mib"].get(group, 0)
            more = round(new - old, 1)
            cells.append(f" {old} | {new} | {f'**{more:+}**' if more > MORE_MIB else f'{more:+}'} |")
        print(f"| {group.replace('_', ' ')} |" + "".join(cells))
    print()


def speed(both):
    print("### Speed: requests a second; for one visitor the middle of the times, ms\n")
    print("| |" + "".join(f" {a['round']} | {b['round']} | |" for a, b in both) + "\n| --- |" + " ---: | ---: | ---: |" * len(both))
    for page in both[0][0]["speed"]["pages"]:
        one = page.endswith("one visitor")
        cells = []
        for a, b in both:
            old, new = (r["speed"]["pages"][page]["p50_ms" if one else "a_second"] for r in (a, b))
            change = new / old - 1 if old else 0
            worse = change if one else -change
            cells.append(f" {old} | {new} | {f'**{change:+.1%}**' if worse > WORSE else f'{change:+.1%}'} |")
        print(f"| {page} |" + "".join(cells))
    cells = []
    for a, b in both:
        old, new = a["speed"]["one_core_mib_s"], b["speed"]["one_core_mib_s"]
        cells.append(f" {old} | {new} | {new / old - 1:+.1%} |")
    print("| *for comparison: one core by itself, MiB a second* |" + "".join(cells) + "\n")


def main(folder):
    results = lines(os.path.join(folder, "results.jsonl"))
    wrong = [r for r in results if not r["ok"]]
    print(f"## {len(results) - len(wrong)} of {len(results)} as they should be\n")
    both = pairs(lines(os.path.join(folder, "rounds.jsonl")))
    if both:
        memory(both)
        speed(both)
    tests(results)
    return bool(results) and not wrong


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(0 if main(sys.argv[1]) else 1)
