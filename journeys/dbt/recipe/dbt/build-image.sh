#!/bin/sh
# Build the image a platform dbt cell runs in, for one exact set of dbt versions, push it to the worker's
# registry, and print it pinned by digest, alone on stdout: that goes on the dbt track (runner.dbt_images).
#
#   recipe/dbt/build-image.sh dbt-trino 1.12.0 --with dbt-core==1.12.8
#   recipe/dbt/build-image.sh dbt 2.0.12 --drivers clickhouse
#
# The first two arguments are what the image is for; each --with pins a package beside it. An adapter needs
# its dbt-core named, and dbt-duckdb its duckdb. --drivers (clickhouse, snowflake) is for dbt v2.
# REGISTRY (default localhost:5000) is the worker's registry. PLATFORM (default linux/arm64, the Mac worker).
set -eu
usage() {
  echo "usage: build-image.sh <package> <version> [--with <name>==<version>]... [--drivers <a,b>]" >&2
  exit 2
}
[ $# -ge 2 ] || usage
package="$1" version="$2"
shift 2
packages="$package==$version" drivers=""
while [ $# -gt 0 ]; do
  [ $# -ge 2 ] || usage
  case "$1" in
    --with) packages="$packages
$2";;
    --drivers) drivers="$(echo "$2" | tr ',' ' ')";;
    *) usage;;
  esac
  shift 2
done

exact='^[a-z0-9][a-z0-9-]*(\[[a-z0-9,-]+\])?==[0-9]+(\.[0-9]+)+((a|b|rc)[0-9]+)?(\.post[0-9]+)?$'
bad="$(printf '%s\n' "$packages" | grep -vE "$exact" || true)"
[ -z "$bad" ] || { echo "not a package at an exact version (name==1.2.3): $bad" >&2; exit 2; }
has() { printf '%s\n' "$packages" | grep -qE "^$1(\[|==)"; }
if printf '%s\n' "$packages" | grep -qE '^dbt-' && ! has dbt-core; then
  echo "an adapter runs with a dbt-core: add --with dbt-core==<version>" >&2; exit 2
fi
if has dbt-duckdb && ! has duckdb; then
  echo "dbt-duckdb runs DuckDB itself: add --with duckdb==<version>" >&2; exit 2
fi

journeys="$(cd "$(dirname "$0")/../.." && pwd)"
registry="${REGISTRY:-localhost:5000}"
packages="$(printf '%s\n' "$packages" | LC_ALL=C sort | tr '\n' ' ' | sed 's/ $//')"
hash="$(printf '%s' "$packages|$drivers" | git hash-object --stdin | cut -c1-12)"
repository="$registry/temper-$(echo "$package" | sed 's/\[.*//')"
ref="$repository:$version-$hash"
metadata="$(mktemp)"
trap 'rm -f "$metadata"' EXIT
echo "building $ref ($packages)" >&2
docker buildx build --platform "${PLATFORM:-linux/arm64}" -f "$journeys/recipe/dbt/Dockerfile" \
  --build-arg "PACKAGES=$packages" --build-arg "DRIVERS=$drivers" -t "$ref" --push \
  --metadata-file "$metadata" "$journeys" >&2
# The digest buildx pushed, from buildx itself. Asking http://localhost:5000 for it can reach another server:
# macOS's AirPlay Receiver answers there on IPv6.
digest="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1])).get("containerimage.digest", ""))' "$metadata")"
case "$digest" in sha256:*) ;; *) echo "no digest for $ref" >&2; exit 1;; esac
echo "$repository@$digest"
