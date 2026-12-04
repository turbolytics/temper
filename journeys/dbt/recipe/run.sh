#!/bin/sh
# Run every cell a report needs, inside the runner container, and exit non-zero
# if any cell fails. The cells, the answer key and the repeat counts come from
# the report manifest (oracle plan), never from this script.
#
#   sh recipe/run.sh <report-id> <results-dir>
#
# A credentialed subject (MotherDuck) reads MOTHERDUCK_TOKEN from the
# environment; if it is unset, the git-ignored .motherduck-token at the repo
# root is read. The token is passed to the container by name only.
set -u
REPORT="$1"; RESULTS="$2"
HERE="$(cd "$(dirname "$0")/.." && pwd)"   # journeys/dbt
P="${JOURNEYS_PROJECT:-journeys-run}"
co() { docker compose -p "$P" -f "$HERE/compose.yml" "$@"; }
MOUNTS="-v $HERE/recipe/oracle:/oracle -v $HERE/subjects:/journeys/subjects -v $HERE/journeys:/journeys/journeys -v $HERE/reports:/journeys/reports"

if [ -z "${MOTHERDUCK_TOKEN:-}" ] && [ -f "$HERE/../../.motherduck-token" ]; then
  MOTHERDUCK_TOKEN="$(cat "$HERE/../../.motherduck-token")"
fi
export MOTHERDUCK_TOKEN="${MOTHERDUCK_TOKEN:-}"

mkdir -p "$RESULTS"
PLAN="$RESULTS/.plan"
trap 'co down -v >/dev/null 2>&1; rm -f "$PLAN"' EXIT

co build runner >/dev/null || exit 1
SERVICES=$(co run --rm --no-deps $MOUNTS runner plan --report "$REPORT" --root /journeys --services) || exit 1
if [ -n "$SERVICES" ]; then
  co up -d --wait $SERVICES || exit 1
fi
co run --rm --no-deps $MOUNTS runner plan --report "$REPORT" --root /journeys > "$PLAN" || exit 1

failed=0
while read -r j s ref k; do
  echo "run $j x $s (reference $ref, K=$k)"
  # </dev/null: docker compose run reads stdin, and would swallow the rest of the plan.
  if ! co run --rm --no-deps -e MOTHERDUCK_TOKEN -e DBT_THREADS -v "$RESULTS":/results $MOUNTS \
      runner run --journey "$j" --subject "$s" --reference "$ref" --k "$k" --root /journeys --out /results </dev/null; then
    echo "FAILED: $j x $s" >&2
    failed=1
  fi
done < "$PLAN"
exit $failed
