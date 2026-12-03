#!/bin/sh
# Pass 2 on parallel server stacks. For each run from 1 to RUNS, part A runs
# in STACKS shards at once, each in its own Compose project (compat-isolate-K)
# whose servers are recreated every RECYCLE checks. Then part B merges the
# shards into the ledger, in project compat-isolate-merge.
#
#   COMPAT_LEDGER=/abs/ledger STACKS=2 sh compat/postgres/recipe/isolate.sh SUBJECT
#
# Reads COMPAT_LEDGER, STACKS (1), RUNS (2), RECYCLE (500), DISK_MIN_GB (20)
# and TEMPER_COMMIT. Exits 1 when a shard fails, and names its log.
set -u
cd "$(dirname "$0")/.." || exit 2
. recipe/lib.sh

subject=${1:?usage: isolate.sh SUBJECT}
: "${COMPAT_LEDGER:?set COMPAT_LEDGER to the ledger folder on the host, so every stack writes the same ledger}"
STACKS=${STACKS:-1}
RUNS=${RUNS:-2}
RECYCLE=${RECYCLE:-500}
DISK_MIN_GB=${DISK_MIN_GB:-20}
TEMPER_COMMIT=${TEMPER_COMMIT:-unknown}
export COMPAT_LEDGER TEMPER_COMMIT

logs=$COMPAT_LEDGER/$subject/isolate/logs
mkdir -p "$logs" || exit 1

# Each project names its own oracle image; the cached layers make the builds quick.
k=0
while [ "$k" -lt "$STACKS" ]; do
	dc "compat-isolate-$k" build -q oracle || exit 1
	k=$((k + 1))
done
dc compat-isolate-merge build -q oracle || exit 1
services=$(dc compat-isolate-merge run --rm --no-deps -T oracle subjects --services "$subject" | tail -1)
[ -n "$services" ] || { echo "isolate.sh: no services for $subject" >&2; exit 1; }
need_disk compat-isolate-merge "$DISK_MIN_GB" || exit 1

# shard K RUN: run one shard to the end, recreating its servers every RECYCLE checks.
shard() {
	project=compat-isolate-$1
	status=1
	while :; do
		need_disk "$project" "$DISK_MIN_GB" || { status=1; break; }
		dc "$project" up -d --wait --force-recreate --renew-anon-volumes $services || { status=1; break; }
		dc "$project" run --rm --no-deps -T oracle isolate "$subject" --shard "$1/$STACKS" --run "$2" --limit "$RECYCLE"
		status=$?
		[ "$status" -eq 3 ] || break
		echo "shard $1/$STACKS, run $2: recycling the servers after $RECYCLE checks"
	done
	dc "$project" down --volumes
	return "$status"
}

run=1
while [ "$run" -le "$RUNS" ]; do
	pids=""
	k=0
	while [ "$k" -lt "$STACKS" ]; do
		shard "$k" "$run" >"$logs/run-$run.shard-$k.log" 2>&1 &
		pids="$pids $!"
		k=$((k + 1))
	done
	failed=0
	k=0
	for pid in $pids; do
		if ! wait "$pid"; then
			echo "isolate.sh: run $run, shard $k/$STACKS failed: see $logs/run-$run.shard-$k.log" >&2
			failed=1
		fi
		k=$((k + 1))
	done
	[ "$failed" -eq 0 ] || exit 1
	echo "isolate.sh: run $run of $RUNS done on $STACKS stacks"
	run=$((run + 1))
done

# Part B replays writes to prove a cause, so it needs the servers too.
status=0
dc compat-isolate-merge up -d --wait --force-recreate --renew-anon-volumes $services || status=1
if [ "$status" -eq 0 ]; then
	dc compat-isolate-merge run --rm --no-deps -T oracle isolate "$subject" --merge --runs "$RUNS" || status=$?
fi
dc compat-isolate-merge down --volumes
[ "$status" -eq 0 ] || echo "isolate.sh: the merge failed" >&2
exit "$status"
