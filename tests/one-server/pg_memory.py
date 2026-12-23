"""What the connections of the control-plane Postgres hold in memory, by kind.

    pg_memory.py LOG ACTIVITY > pg-memory.json

LOG is what Postgres wrote after `pg_log_backend_memory_contexts(pid)` for every connection;
ACTIVITY has one JSON line per connection (`pid`, `anon_kib`, ...). A context's size is what it took
from malloc, its name says what it is for. Postgres names at most 100 children of a context, the
newest first, and sums up the rest: those are `not named` here. Anon memory beyond the sum of all
contexts is the program's own (relocated tables, stack) and what malloc keeps after a free."""

import json
import re
import sys

HEAD = re.compile(r"logging memory contexts of PID (\d+)")
CONTEXT = re.compile(r"level: \d+; ([^:]+): (\d+) total in \d+ blocks; (\d+) free")
REST = re.compile(r"level: \d+; (\d+) more child contexts containing (\d+) total in \d+ blocks; (\d+) free")
PID = re.compile(r"\[(\d+)\]")  # of Debian's log_line_prefix: '%m [%p] %q%u@%d '

CATALOG, STATEMENTS, SESSION, REST_KIND, OTHER = (
    "catalog and relation cache", "prepared statements", "the session's own", "not named", "other",
)
KINDS = {
    **dict.fromkeys(("CacheMemoryContext", "index info", "relation rules", "Type information cache",
                     "Operator class cache", "Relcache by OID", "CatalogCache", "TableSpace cache"), CATALOG),
    **dict.fromkeys(("CachedPlanSource", "CachedPlanQuery", "CachedPlan", "Prepared Queries"), STATEMENTS),
    **dict.fromkeys(("TopMemoryContext", "TopPortalContext", "MessageContext", "TopTransactionContext",
                     "smgr relation context", "GUCMemoryContext", "GUC hash table"), SESSION),
}


def main():
    log, activity = sys.argv[1:3]
    rows = {}
    with open(activity) as f:
        for line in filter(str.strip, f):
            row = json.loads(line)
            rows[str(row["pid"])] = {**row, "contexts_kib": 0.0, "free_kib": 0.0, "kinds_kib": {}, "statements": 0}
    with open(log, errors="replace") as f:
        for line in f:
            head = HEAD.search(line)
            owner = head or PID.search(line)
            row = rows.get(owner.group(1)) if owner else None
            if row is None:
                continue
            rest = REST.search(line)
            found = rest or CONTEXT.search(line)
            if not found:
                continue
            kind = REST_KIND if rest else KINDS.get(found.group(1), OTHER)
            total, free = int(found.group(2)) / 1024, int(found.group(3)) / 1024
            row["contexts_kib"] += total
            row["free_kib"] += free
            row["kinds_kib"][kind] = row["kinds_kib"].get(kind, 0.0) + total
            row["statements"] += found.group(1) == "CachedPlanSource"
    for row in rows.values():
        row["contexts_kib"], row["free_kib"] = round(row["contexts_kib"]), round(row["free_kib"])
        row["kinds_kib"] = {k: round(v) for k, v in row["kinds_kib"].items()}
    json.dump(sorted(rows.values(), key=lambda r: -r["anon_kib"]), sys.stdout, indent=2)


if __name__ == "__main__":
    main()
