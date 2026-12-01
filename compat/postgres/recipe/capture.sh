#!/bin/sh
# recipe/capture.sh APP   (an app under apps/, such as django)
# Runs APP's test suite against a fresh PostgreSQL 17.12 that logs every
# statement, through the recording proxy, then writes:
#   corpus/apps/APP.sql, APP.refs.json   the text corpus, from the server log
#   corpus/apps/APP.wire.jsonl.gz        the wire recording, for a protocol replay
# A recording over 50 MB stays in corpus/.capture: corpus/apps/APP.wire.json
# holds its sha256 and size, and the file goes to the private results repository.
# CAPTURE_HOST=capture runs the app straight against the server, with no
# recording: the parity check compares the two.
set -e
cd "$(dirname "$0")/.."
app="$1"
[ -x "apps/$app/run.sh" ] || { echo "usage: recipe/capture.sh APP (one of: $(ls apps | grep -v Dockerfile | tr '\n' ' '))" >&2; exit 2; }
host="${CAPTURE_HOST:-recorder}"
export CAPTURE_APP="$app"
if [ -f "apps/$app/Dockerfile" ]; then export CAPTURE_DOCKERFILE="$app/Dockerfile"; fi
mkdir -p corpus/.capture
rm -f "corpus/.capture/$app.wire.jsonl.gz"
docker compose --profile capture rm -sfv capture recorder >/dev/null 2>&1 || true
docker compose --profile capture up -d --wait capture recorder
docker compose --profile capture build app
docker compose --profile capture run --rm -T -e PGHOST="$host" app sh "/apps/$app/run.sh" > "corpus/.capture/$app.out"
version=$(tail -1 "corpus/.capture/$app.out")
docker compose --profile capture stop recorder   # SIGTERM: the recorder writes its file
docker compose --profile capture logs --no-log-prefix capture > "corpus/.capture/$app.log"
docker compose --profile capture rm -sfv capture recorder >/dev/null
if [ "$host" != recorder ]; then
  echo "$app: captured straight from the server, no recording (summary in corpus/.capture/$app.out)"
  exit 0
fi
docker compose run --rm --no-deps -T oracle weights file "$app" "$version" "/corpus/.capture/$app.log"
status=0
docker compose run --rm --no-deps -T oracle weights check "$app" || status=1
rec="corpus/.capture/$app.wire.jsonl.gz"
bytes=$(wc -c < "$rec" | tr -d ' ')
if [ "$bytes" -gt 52428800 ]; then
  sum=$(shasum -a 256 "$rec" | cut -d' ' -f1)
  printf '{"file": "%s.wire.jsonl.gz", "sha256": "%s", "bytes": %s}\n' "$app" "$sum" "$bytes" > "corpus/apps/$app.wire.json"
  rm -f "corpus/apps/$app.wire.jsonl.gz"
  echo "$app: the recording is $bytes bytes, over 50 MB: copy $rec to the results repository"
else
  mv "$rec" "corpus/apps/$app.wire.jsonl.gz"
  rm -f "corpus/apps/$app.wire.json"
fi
exit $status
