#!/usr/bin/env bash
# How many locks one transaction can hold in a database with the settings of Oxarium's image, and how many empty tables it
# can make: a restore of a whole schema is one transaction (a table with a text column and a primary key takes four).
#
#   tests/compare/locks.sh        env: IMAGE (postgres:18-trixie)
set -euo pipefail
IMAGE=${IMAGE:-postgres:18-trixie}
name=oxarium-locks-$$
trap 'docker rm -f "$name" >/dev/null 2>&1 || true' EXIT
ask() { docker exec -i "$name" psql -XqAt -v ON_ERROR_STOP=1 -U postgres 2>&1; }

echo "| connections | shared buffers | locks for each | counted from the settings | held: advisory locks | held: tables of 4 locks | shared memory, MiB |"
echo "| --- | --- | --- | --- | --- | --- | --- |"
for given in "17 32MB 64" "17 32MB 128" "17 32MB 256" "18 64MB 64" "60 256MB 64" "107 64MB 64" "107 1GB 64" "107 64MB 128" "107 64MB 256"; do
  read -r connections buffers each <<<"$given"
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker run -d --name "$name" --shm-size 256m -e POSTGRES_PASSWORD=x "$IMAGE" -c max_connections="$connections" -c shared_buffers="$buffers" \
    -c max_locks_per_transaction="$each" -c max_worker_processes=4 -c max_wal_senders=0 -c wal_level=replica >/dev/null
  for _ in $(seq 1 60); do
    [ "$(ask <<<'SELECT 1' || true)" != 1 ] || [ "$(docker logs "$name" 2>&1 | grep -c 'ready to accept connections')" -lt 2 ] || break
    sleep 0.5
  done
  counted=$(ask <<<"SELECT current_setting('max_locks_per_transaction')::int * (current_setting('max_connections')::int
    + current_setting('autovacuum_worker_slots')::int + current_setting('max_worker_processes')::int + current_setting('max_wal_senders')::int
    + 2 + current_setting('max_prepared_transactions')::int)")
  advisory=$(ask <<'SQL' | sed -n 's/^NOTICE:  held //p'
DO $$ DECLARE n int := 0; BEGIN
  LOOP PERFORM pg_advisory_xact_lock(n); n := n + 1; END LOOP;
EXCEPTION WHEN out_of_memory THEN RAISE NOTICE 'held %', n; END $$;
SQL
)
  tables=$(ask <<'SQL' | sed -n 's/^NOTICE:  held //p'
DO $$ DECLARE n int := 0; BEGIN
  LOOP EXECUTE format('CREATE TABLE t%s (id int PRIMARY KEY, body text)', n); n := n + 1; END LOOP;
EXCEPTION WHEN out_of_memory THEN RAISE NOTICE 'held %', n; END $$;
SQL
)
  memory=$(ask <<<"SELECT current_setting('shared_memory_size')")
  echo "| $connections | $buffers | $each | $counted | $advisory | $tables | $memory |"
done
