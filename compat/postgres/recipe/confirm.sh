#!/bin/sh
# Confirmation rounds on parallel server stacks: until ROUNDS rounds are
# complete, start up to STACKS missing rounds at once, round K of a batch in
# Compose project compat-confirm-K on recreated servers. Then tally them into
# confirm.json beside report.json.
#
#   RESULTS=/abs/temper-platform/results STACKS=2 sh compat/postgres/recipe/confirm.sh SUBJECT
#
# Reads RESULTS, STACKS (1), ROUNDS (10) and DISK_MIN_GB (20).
set -u
cd "$(dirname "$0")/.." || exit 2
. recipe/lib.sh

subject=${1:?usage: confirm.sh SUBJECT}
: "${RESULTS:?set RESULTS to a checkout of the private results repository}"
STACKS=${STACKS:-1}
ROUNDS=${ROUNDS:-10}
DISK_MIN_GB=${DISK_MIN_GB:-20}
results=$(cd "$RESULTS" && pwd)/postgres
COMPAT_LEDGER=$results/ledger
export COMPAT_LEDGER
logs=$COMPAT_LEDGER/$subject/confirm/logs
mkdir -p "$logs" || exit 1

oracle() {
	_project=$1
	shift
	dc "$_project" run --rm --no-deps -T -v "$results:/results" oracle "$@"
}

k=0
while [ "$k" -lt "$STACKS" ]; do
	dc "compat-confirm-$k" build -q oracle || exit 1
	k=$((k + 1))
done
services=$(oracle compat-confirm-0 subjects --services "$subject" | tail -1)
[ -n "$services" ] || { echo "confirm.sh: no services for $subject" >&2; exit 1; }

# round K N: round N on stack K's freshly created servers.
round() {
	project=compat-confirm-$1
	status=1
	if dc "$project" up -d --wait --force-recreate --renew-anon-volumes $services; then
		oracle "$project" confirm "$subject" --round "$2"
		status=$?
	fi
	dc "$project" down --volumes
	return "$status"
}

while :; do
	todo=$(oracle compat-confirm-0 confirm "$subject" --missing "$ROUNDS" | tail -1) || exit 1
	[ -n "$todo" ] || break
	need_disk compat-confirm-0 "$DISK_MIN_GB" || exit 1
	pids=""
	names=""
	k=0
	for n in $todo; do
		[ "$k" -lt "$STACKS" ] || break
		round "$k" "$n" >"$logs/round-$n.log" 2>&1 &
		pids="$pids $!"
		names="$names $n"
		k=$((k + 1))
	done
	failed=0
	set -- $names
	for pid in $pids; do
		if ! wait "$pid"; then
			echo "confirm.sh: round $1 failed: see $logs/round-$1.log" >&2
			failed=1
		fi
		shift
	done
	[ "$failed" -eq 0 ] || exit 1
done
oracle compat-confirm-0 confirm "$subject" --tally "/results/reports/$subject"
