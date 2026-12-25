#!/usr/bin/env bash
# How many locks one transaction holds until its end for each thing that it makes: what a restore of a whole schema needs
# room for (locks.sh says how much room there is). Counted in pg_locks after one and after eleven of them.
#
#   tests/compare/lock-kinds.sh        env: IMAGE (postgres:18-trixie)
set -euo pipefail
IMAGE=${IMAGE:-postgres:18-trixie}
name=oxarium-lock-kinds-$$
trap 'docker rm -f "$name" >/dev/null 2>&1 || true' EXIT
ask() { docker exec -i "$name" psql -XqAt -v ON_ERROR_STOP=1 -U postgres 2>&1; }
docker run -d --name "$name" --shm-size 256m -e POSTGRES_PASSWORD=x "$IMAGE" >/dev/null
for _ in $(seq 1 120); do
  [ "$(docker logs "$name" 2>&1 | grep -c 'ready to accept connections')" -lt 2 ] || break
  sleep 0.5
done
ask <<'SQL'
DO $$ BEGIN FOR n IN 1..11 LOOP
  EXECUTE format('CREATE TABLE b%s (id int NOT NULL, body text, other int)', n);
  EXECUTE format('CREATE TABLE r%s (id int NOT NULL, body text)', n);
  EXECUTE format('ALTER TABLE r%s ENABLE ROW LEVEL SECURITY', n);
  EXECUTE format('CREATE FUNCTION g%s() RETURNS int LANGUAGE sql AS ''SELECT 1''', n);
END LOOP; END $$;
CREATE TABLE parent (id int PRIMARY KEY);
CREATE FUNCTION touch() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN RETURN NEW; END';
CREATE ROLE somebody;
SQL
held() { # how many, statement with %s: every lock as `kind of lock, on what, how many`
  ask <<SQL
BEGIN;
DO \$do\$ BEGIN FOR n IN 1..$1 LOOP EXECUTE format(\$s\$$2\$s\$, n); END LOOP; END \$do\$;
SELECT k.kind || '|' || count(*) FROM (
  SELECT DISTINCT l.locktype || ' ' || coalesce(
           CASE WHEN c.relnamespace = 'pg_catalog'::regnamespace THEN c.relname::text
                WHEN c.relkind = 'i' AND c.relname LIKE 'pg_toast%' THEN 'toast index'
                WHEN c.relkind = 'r' THEN 'table' WHEN c.relkind = 'i' THEN 'index' WHEN c.relkind = 't' THEN 'toast table'
                WHEN c.relkind = 'v' THEN 'view' WHEN c.relkind = 'S' THEN 'sequence' END,
           l.classid::regclass::text, 'itself') AS kind,
         l.relation, l.classid, l.objid, l.objsubid, l.transactionid::text AS xid, l.virtualxid
    FROM pg_locks l LEFT JOIN pg_class c ON c.oid = l.relation WHERE l.pid = pg_backend_pid()) k
 GROUP BY k.kind ORDER BY k.kind;
ROLLBACK;
SQL
}
echo "| what one transaction makes | locks for each | on |"
echo "| --- | --- | --- |"
row() { # name, statement
  held 1 "$2" > one.txt || true
  held 11 "$2" > more.txt || true
  if grep -q ERROR one.txt more.txt; then echo "| $1 | failed | $(grep -h ERROR one.txt more.txt | head -1) |"; return; fi
  awk -F'|' -v name="$1" 'NR == FNR { one[$1] = $2; next } { d = ($2 - one[$1]) / 10; if (d != 0) { sum += d; on = on (on == "" ? "" : ", ") $1 " " d } }
    END { print "| " name " | " sum + 0 " | " on " |" }' one.txt more.txt
}
row "table without long values" 'CREATE TABLE t%s (id int NOT NULL)'
row "table" 'CREATE TABLE t%s (id int NOT NULL, body text)'
row "table with a primary key" 'CREATE TABLE t%s (id int PRIMARY KEY, body text)'
row "table with an identity" 'CREATE TABLE t%s (id int GENERATED ALWAYS AS IDENTITY, body text)'
row "table with a default" 'CREATE TABLE t%s (id int NOT NULL DEFAULT 1, body text)'
row "primary key, later" 'ALTER TABLE b%s ADD PRIMARY KEY (id)'
row "unique, later" 'ALTER TABLE b%s ADD UNIQUE (id)'
row "check, later" 'ALTER TABLE b%s ADD CHECK (id > 0)'
row "foreign key, later" 'ALTER TABLE b%s ADD FOREIGN KEY (other) REFERENCES parent (id)'
row "index" 'CREATE INDEX ON b%s (id)'
row "sequence" 'CREATE SEQUENCE s%s'
row "view" 'CREATE VIEW v%s AS SELECT p.id, b.body FROM parent p, b1 b'
row "function" 'CREATE FUNCTION f%s() RETURNS int LANGUAGE sql AS $f$SELECT 1$f$'
row "type" $'CREATE TYPE e%s AS ENUM (\'a\')'
row "trigger" 'CREATE TRIGGER x BEFORE UPDATE ON b%s FOR EACH ROW EXECUTE FUNCTION touch()'
row "policy" 'CREATE POLICY p ON r%s USING (true)'
row "row level security" 'ALTER TABLE b%s ENABLE ROW LEVEL SECURITY'
row "grant on a table" 'GRANT SELECT ON b%s TO somebody'
row "grant on a function" 'GRANT EXECUTE ON FUNCTION g%s() TO somebody'
row "grant on one column" 'GRANT SELECT (id) ON b%s TO somebody'
row "row written" 'INSERT INTO b%s VALUES (1, $f$a$f$, 1)'
row "schema" 'CREATE SCHEMA n%s'
rm -f one.txt more.txt
