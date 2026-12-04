#!/bin/sh
# Run one journey against one subject, K times on fresh state, writing the
# ledger under <results>/ledger/<journey>.<subject>/runs.jsonl.
#
#   sh recipe/run.sh <journey-id> <subject-id> <k> <results-dir>
#
# PROVISIONAL: the exact way the oracle reaches Docker and dbt (host venv vs a
# docker-socket-mounted oracle container) is finalized by the plan's gated live
# smoke (Task 6 Step 5). Today this drives the host oracle, which shells out to
# `docker compose` to bring the subject up and run dbt in the pinned runner.
set -e
JOURNEY="$1"; SUBJECT="$2"; K="$3"; RESULTS="$4"
HERE="$(cd "$(dirname "$0")/.." && pwd)"   # journeys/dbt

: "${PYTHON:=python3}"
"$PYTHON" -m journeys run \
  --journey "$JOURNEY" --subject "$SUBJECT" --reference postgres.local \
  --k "$K" --root "$HERE" --out "$RESULTS"
