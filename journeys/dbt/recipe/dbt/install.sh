#!/bin/sh
# Inside a dbt image's build (Dockerfile here): install one exact set of dbt packages into /opt/dbt.
#
#   install.sh "<name==version> ..." "<driver> ..."
#
# Drivers (clickhouse, snowflake) are for dbt v2, which downloads each database's ADBC driver on first use. A
# cell's network may have no route to the internet, so they are fetched here into /opt/dbt-drivers, where the
# oracle finds them beside the binary (runner_io.drivers_for).
set -eu
packages="${1:?usage: install.sh <packages> [drivers]}"
drivers="${2:-}"
python -m venv /opt/dbt
# shellcheck disable=SC2086  # a list: one word each
/opt/dbt/bin/pip install --no-cache-dir $packages
# shellcheck disable=SC2086
/opt/dbt/bin/python - $packages <<'PY'
import importlib.metadata as m, re, sys
wrong = []
for want in sys.argv[1:]:
    name, version = re.sub(r"\[.*?\]", "", want).split("==")
    got = m.version(name)
    print(f"{name} {got}")
    if got != version:
        wrong.append(f"{name} is {got}, asked for {version}")
sys.exit("; ".join(wrong) or 0)
PY
/opt/dbt/bin/dbt --version
for p in $packages; do
  case "$p" in duckdb==*) pip install --no-cache-dir "$p";; esac  # the oracle opens the file dbt wrote
done
for d in $drivers; do
  case "$d" in
    clickhouse) profile='      type: clickhouse\n      host: 127.0.0.1\n      port: 8123\n      user: default\n      password: ""\n      schema: default\n';;
    snowflake) profile='      type: snowflake\n      account: placeholder\n      user: u\n      password: p\n      role: r\n      warehouse: w\n      database: d\n      schema: s\n';;
    *) echo "no profile for the driver $d (known: clickhouse, snowflake)" >&2; exit 1;;
  esac
  mkdir -p /tmp/drv && cd /tmp/drv
  printf 'name: drv\nversion: "1.0"\nprofile: drv\n' > dbt_project.yml
  # shellcheck disable=SC2059  # the profile's \n are line breaks
  printf "drv:\n  target: d\n  outputs:\n    d:\n$profile" > profiles.yml
  # `dbt debug` fetches the driver before it finds there is no server, so its failure is expected.
  XDG_CACHE_HOME=/opt/dbt-drivers /opt/dbt/bin/dbt debug --profiles-dir . >/dev/null 2>&1 || true
  find /opt/dbt-drivers -name "libadbc_driver_$d-*.so" | grep . || { echo "dbt fetched no $d driver" >&2; exit 1; }
  cd / && rm -rf /tmp/drv
done
