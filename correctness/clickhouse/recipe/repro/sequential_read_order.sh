#!/bin/bash
# A read with select_sequential_consistency=1 returns without a quorum insert
# that was acknowledged before the read began, and raises no error.
#
# Three replicas, insert_quorum=2, insert_quorum_parallel=0. Replica c is held
# back from fetching while a large insert and then a small insert reach their
# quorum on a and b. When c resumes, it fetches both parts at once and the
# small one arrives first. From then until the large fetch ends, a sequential
# read on c passes its check, because c holds the last quorum part, and
# returns without the large insert.
#
#   recipe/repro/sequential_read_order.sh [version]    exit 1 when the stale read happens
set -u
cd "$(dirname "$0")/../.."
V=${1:-26.11}; S=${V//./}
D=(docker compose -f compose.yml -p chrace-$S)
cq() {
  local n=$1 out rc; shift
  out=$("${D[@]}" exec -T ch-$S-$n clickhouse-client "$@" 2>&1); rc=$?
  printf '%s\n' "$out" | grep -v 'WARNING: Error loading config' | grep -v '^$'
  return $rc
}
"${D[@]}" down -v >/dev/null 2>&1
"${D[@]}" up -d keeper-$S-{1,2,3} ch-$S-{a,b,c} >/dev/null 2>&1
for n in a b c; do
  until cq $n -q "SELECT count() FROM system.zookeeper WHERE path = '/'" >/dev/null 2>&1; do sleep 1; done
  # Replica c fetches at 3 MB/s, so the large part takes about 10 s to arrive.
  SLOW=""; [ $n = c ] && SLOW=" SETTINGS max_replicated_fetches_network_bandwidth = 3000000"
  cq $n -q "CREATE DATABASE t; CREATE TABLE t.q (id UInt64, pad UInt64) ENGINE = ReplicatedMergeTree('/t/q', '{replica}') ORDER BY id$SLOW" || exit 2
done
echo "version: $(cq a -q 'SELECT version()')"
Q=(--insert_quorum=2 --insert_quorum_parallel=0 --async_insert=0)
SEQ=(--select_sequential_consistency=1)
COUNT="SELECT countIf(id < 3000000), countIf(id >= 9000000000) FROM t.q"

cq c -q "SYSTEM STOP FETCHES t.q"
cq a "${Q[@]}" -q "INSERT INTO t.q SELECT number, rand64() FROM numbers(3000000)" || exit 2
echo "insert 1 acknowledged with quorum: 3000000 rows, about 36 MB"
cq a "${Q[@]}" -q "INSERT INTO t.q SELECT 9000000000 + number, 0 FROM numbers(100)" || exit 2
echo "insert 2 acknowledged with quorum: 100 rows"

echo "control: c holds neither part, so a sequential read on c must be refused:"
cq c "${SEQ[@]}" -q "$COUNT" | grep -o "Code: [0-9]*.*quorum of other replicas" | head -1

cq c -q "SYSTEM START FETCHES t.q"
for i in $(seq 1 50); do
  [ "$(cq c -q 'SELECT countIf(id >= 9000000000) FROM t.q')" = "100" ] && break; sleep 0.2
done
echo "c (plain read) holds [insert 1 rows, insert 2 rows]: $(cq c -q "$COUNT" | tr '\t' ' ')"
GOT=$(cq c "${SEQ[@]}" -q "$COUNT" | tr '\t' ' ' | cut -c1-200)
echo "sequential read on c returned:                      $GOT"
cq c -q "SYSTEM SYNC REPLICA t.q"
echo "after the large fetch ends, a sequential read returns: $(cq c "${SEQ[@]}" -q "$COUNT" | tr '\t' ' ')"
"${D[@]}" down -v >/dev/null 2>&1
if [ "$GOT" = "0 100" ]; then
  echo "STALE: the read missed insert 1, acknowledged before it began, and raised no error"; exit 1
fi
echo "ok: the read returned every acknowledged row or was refused"
