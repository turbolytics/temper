#!/bin/sh
# Run every cell a report needs, inside the runner container, and exit non-zero
# if any cell fails. The cells, the answer key and the repeat counts come from
# the report manifest (oracle plan), never from this script.
#
#   sh recipe/run.sh <report-id> <results-dir>
#
# A credentialed subject names the environment variable its credential is in
# (secret_env). Export it before running; this script passes it into the
# container by name only and never reads or writes a credential itself.
set -u
REPORT="$1"; RESULTS="$2"
HERE="$(cd "$(dirname "$0")/.." && pwd)"   # journeys/dbt
P="${JOURNEYS_PROJECT:-journeys-run}"
co() { docker compose -p "$P" -f "$HERE/compose.yml" "$@"; }
MOUNTS="-v $HERE/recipe/oracle:/oracle -v $HERE/subjects:/journeys/subjects -v $HERE/journeys:/journeys/journeys -v $HERE/reports:/journeys/reports"

mkdir -p "$RESULTS"
PLAN="$RESULTS/.plan"
trap 'co down -v >/dev/null 2>&1; rm -f "$PLAN"' EXIT

co build runner >/dev/null || exit 1
SERVICES=$(co run --rm --no-deps $MOUNTS runner plan --report "$REPORT" --root /journeys --services) || exit 1
if [ -n "$SERVICES" ]; then
  co up -d --wait $SERVICES || exit 1
fi
co run --rm --no-deps $MOUNTS runner plan --report "$REPORT" --root /journeys > "$PLAN" || exit 1
SECRETS=""
for name in $(co run --rm --no-deps $MOUNTS runner plan --report "$REPORT" --root /journeys --secret-env); do
  SECRETS="$SECRETS -e $name"
done

failed=0
while read -r j s ref k; do
  echo "run $j x $s (reference $ref, K=$k)"
  # </dev/null: docker compose run reads stdin, and would swallow the rest of the plan.
  if ! co run --rm --no-deps $SECRETS -e DBT_THREADS -v "$RESULTS":/results $MOUNTS \
      runner run --journey "$j" --subject "$s" --reference "$ref" --k "$k" --root /journeys --out /results </dev/null; then
    echo "FAILED: $j x $s" >&2
    failed=1
  fi
done < "$PLAN"
exit $failed
