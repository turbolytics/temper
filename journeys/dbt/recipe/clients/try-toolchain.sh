#!/bin/sh
# Run one Starburst driver toolchain image against a compose service, the way the worker runs it, and print
# its out.json: for checking a toolchain by hand, before a matrix run.
#
#   recipe/clients/try-toolchain.sh <image> <service> <in.json> [platform]
#
# <service> is starburst-local or trino-federated (compose.yml). Each try gets its own schema in the lake
# catalog, dropped afterwards: the two servers share one Iceberg catalog but keep table files on their own
# disks, so a schema made on one can't be read on the other. platform: linux/amd64 for starburst-odbc.
set -eu
image="${1:?usage: try-toolchain.sh <image> <service> <in.json> [platform]}"
service="${2:?service}"
in="${3:?in.json}"
platform="${4:-}"
here="$(cd "$(dirname "$0")/../.." && pwd)"
compose() { docker compose -f "$here/compose.yml" "$@"; }

compose up -d --wait "$service" >&2
net="$(docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}}{{end}}' "$(compose ps -q "$service")")"
schema="j_try_$(date +%s)_$$"
cli() {
  docker run --rm --network "$net" \
    trinodb/trino:484@sha256:0d22d9d4333a49dbb3194118d9a14e6726ed90f7eb76afdfe883df90a8b6ece1 \
    trino --server "http://$service:8080" --user temper --execute "$1"
}
cli "CREATE SCHEMA lake.$schema" >&2

io="$(mktemp -d)"
chmod 777 "$io"
cp "$in" "$io/in.json"
set -- --rm --network "$net" --read-only --tmpfs /tmp --user 65532:65532 --cap-drop ALL \
  -e TRINO_HOST="$service" -e TRINO_PORT=8080 -e TRINO_USER=temper -e TRINO_CATALOG=lake -e TRINO_SCHEMA="$schema" \
  -v "$io:/io"
if [ -n "$platform" ]; then set -- "$@" --platform "$platform"; fi
docker run "$@" "$image" /io/in.json /io/out.json || echo "toolchain exited $?" >&2
cat "$io/out.json" 2>/dev/null || echo "no out.json" >&2
cli "DROP SCHEMA lake.$schema CASCADE" >&2 || true
rm -rf "$io"
