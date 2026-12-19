#!/bin/sh
# Build each Starburst driver's toolchain image (client.toolchain_images), push it to the worker's registry,
# and pin it by digest in a matrix file's tracks:
#
#   recipe/clients/build-images.sh <temper-platform>/matrices/starburst-drivers.yml
#
# REGISTRY (default localhost:5000) is the worker's registry. PLATFORM (default linux/arm64, the Mac worker)
# is the platform of every image but starburst-odbc, which Starburst ships for linux/amd64 only.
set -eu
matrix="${1:?usage: build-images.sh <matrix.yml>}"
here="$(cd "$(dirname "$0")" && pwd)"
registry="${REGISTRY:-localhost:5000}"
platform="${PLATFORM:-linux/arm64}"

# slug version platform context dockerfile build-arg
images="
trino-python 0.341.0 $platform python Dockerfile.trino DRIVER=trino
trino-adbc 0.9.0 $platform python Dockerfile.trino DRIVER=adbc-trino
trino-jdbc 484 $platform jdbc Dockerfile.trino -
trino-go v1.6.0 $platform go Dockerfile -
trino-node 0.2.9 $platform nodejs Dockerfile.trino -
starburst-odbc 3.2.6.286 linux/amd64 python Dockerfile.starburst-odbc -
"

echo "$images" | while read -r slug version plat context dockerfile arg; do
  [ -n "$slug" ] || continue
  ref="$registry/temper-client-$slug:$version"
  set -- --platform "$plat" -f "$here/$context/$dockerfile" -t "$ref" --push
  [ "$arg" = - ] || set -- "$@" --build-arg "$arg"
  echo "building $ref ($plat)" >&2
  docker buildx build "$@" "$here/$context" >&2
  # The digest the registry serves for the tag, from its own header (buildx imagetools can't always read a
  # plain-HTTP local registry). A local registry speaks HTTP; any other, HTTPS.
  case "$registry" in localhost:*|127.0.0.1:*) scheme=http;; *) scheme=https;; esac
  digest="$(curl -fsSI "$scheme://$registry/v2/temper-client-$slug/manifests/$version" \
    -H 'Accept: application/vnd.oci.image.index.v1+json' \
    -H 'Accept: application/vnd.docker.distribution.manifest.list.v2+json' \
    -H 'Accept: application/vnd.oci.image.manifest.v1+json' \
    -H 'Accept: application/vnd.docker.distribution.manifest.v2+json' \
    | tr -d '\r' | awk -F': ' 'tolower($1) == "docker-content-digest" {print $2; exit}')"
  [ -n "$digest" ] || { echo "no digest for $ref" >&2; exit 1; }
  pinned="$registry/temper-client-$slug@$digest"
  pin_platform=""
  [ "$plat" = linux/amd64 ] && pin_platform="linux/amd64"
  python3 - "$matrix" "$slug" "$pinned" "$pin_platform" <<'PY'
import re, sys
path, slug, image, platform = sys.argv[1:5]
lines = open(path).read().split("\n")
out, i, done = [], 0, False
while i < len(lines):
    line = lines[i]
    if line == f"- component: {slug}" and not done:
        block = [line]
        i += 1
        while i < len(lines) and lines[i].startswith("  "):
            if not re.match(r"  (image|platform):", lines[i]):
                block.append(lines[i])
            i += 1
        block.append(f"  image: {image}")
        if platform:
            block.append(f"  platform: {platform}")
        out += block
        done = True
        continue
    out.append(line)
    i += 1
if not done:
    sys.exit(f"{path} has no track for {slug}")
open(path, "w").write("\n".join(out))
PY
  echo "$slug $pinned" 
done
