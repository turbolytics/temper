# The runner: dbt-core 1.x + the postgres adapter + the journeys oracle, on one
# image. The oracle runs here, inside the Compose network, so it reaches each
# subject by its service name and drives dbt as a local subprocess. dbt 2
# refuses the postgres adapter, so the version is pinned to 1.x.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates postgresql-client \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir "dbt-core==1.12.8" "dbt-postgres==1.11.0" "psycopg[binary]==3.3.9" "PyYAML==6.0.3"
# dbt-duckdb for DuckDB subjects, local or shared. DuckDB is pinned, so two
# DuckDB subjects run the same engine and version drift cannot look like a finding.
RUN pip install --no-cache-dir "dbt-duckdb==1.11.1" "duckdb==2.0.1" \
    && python -c "import duckdb; duckdb.connect().execute('INSTALL motherduck')"
# dbt-redshift for Redshift subjects run with dbt v1 (the `dbt` on PATH).
RUN pip install --no-cache-dir "dbt-redshift==1.11.2"
# dbt-clickhouse for ClickHouse subjects run with dbt v1; it brings clickhouse-connect,
# which the runner reads ClickHouse tables with. dbt v2 supports ClickHouse itself.
RUN pip install --no-cache-dir "dbt-clickhouse==1.10.4"
# dbt-snowflake for Snowflake subjects run with dbt v1; it brings
# snowflake-connector-python, which the runner reads Snowflake tables with.
RUN pip install --no-cache-dir "dbt-snowflake==1.12.6"
# dbt v2 in its own environment, so its `dbt` never shadows v1's. A subject
# runs it by naming dbt_bin: /opt/dbt2/bin/dbt. The package downloads the
# prebuilt wheel for this platform and checks it against a pinned sha256.
RUN python -m venv /opt/dbt2 && /opt/dbt2/bin/pip install --no-cache-dir "dbt==2.0.12" \
    && /opt/dbt2/bin/dbt --version
# dbt v2 downloads each database's driver (ADBC) on first use, and a run's
# network has no route to the internet. So download them now, for this dbt v2:
# `dbt debug` against a ClickHouse profile fetches the ClickHouse driver even
# with no server to reach. The oracle runs dbt v2 with XDG_CACHE_HOME set to this
# read-only folder (runner_io.dbt2_env): given a writable cache, dbt v2 tries to
# refresh the driver online, which fails with no internet.
RUN mkdir -p /tmp/drv && cd /tmp/drv \
    && printf 'name: drv\nversion: "1.0"\nprofile: drv\n' > dbt_project.yml \
    && printf 'drv:\n  target: d\n  outputs:\n    d:\n      type: clickhouse\n      host: 127.0.0.1\n      port: 8123\n      user: default\n      password: ""\n      schema: default\n' > profiles.yml \
    && (XDG_CACHE_HOME=/opt/dbt2-drivers /opt/dbt2/bin/dbt debug --profiles-dir . >/dev/null 2>&1 || true) \
    && find /opt/dbt2-drivers -name 'libadbc_driver_clickhouse-*.so' | grep -q . \
    && cd / && rm -rf /tmp/drv
# The dbt 2.1 line's beta, beside 2.0.x, with the drivers it downloads (it ships
# adbc_clickhouse 0.1.2, 2.0.x ships 0.1.1). A platform cell picks it by version:
# the dbt component's bin maps "2.1" to /opt/dbt21/bin/dbt, and the oracle runs a
# binary with the drivers beside it (runner_io.drivers_for: /opt/dbt21-drivers).
RUN python -m venv /opt/dbt21 && /opt/dbt21/bin/pip install --no-cache-dir "dbt==2.1.0b1" \
    && /opt/dbt21/bin/dbt --version \
    && mkdir -p /tmp/drv && cd /tmp/drv \
    && printf 'name: drv\nversion: "1.0"\nprofile: drv\n' > dbt_project.yml \
    && printf 'drv:\n  target: d\n  outputs:\n    d:\n      type: clickhouse\n      host: 127.0.0.1\n      port: 8123\n      user: default\n      password: ""\n      schema: default\n' > profiles.yml \
    && (XDG_CACHE_HOME=/opt/dbt21-drivers /opt/dbt21/bin/dbt debug --profiles-dir . >/dev/null 2>&1 || true) \
    && find /opt/dbt21-drivers -name 'libadbc_driver_clickhouse-0.1.2.so' | grep -q . \
    && cd / && rm -rf /tmp/drv
# The 2.0 line's current release, for the dbt-on-Snowflake matrix, at a path that
# doesn't name the patch: a new 2.0.x is a rebuild and a platform track change, not a
# new path. /opt/dbt2 stays 2.0.12, the version the ClickHouse matrices ran. A cell
# picks it by its exact version (runner.dbt_by_version).
RUN python -m venv /opt/dbt20 && /opt/dbt20/bin/pip install --no-cache-dir "dbt==2.0.19" \
    && /opt/dbt20/bin/dbt --version \
    && mkdir -p /tmp/drv && cd /tmp/drv \
    && printf 'name: drv\nversion: "1.0"\nprofile: drv\n' > dbt_project.yml \
    && printf 'drv:\n  target: d\n  outputs:\n    d:\n      type: clickhouse\n      host: 127.0.0.1\n      port: 8123\n      user: default\n      password: ""\n      schema: default\n' > profiles.yml \
    && (XDG_CACHE_HOME=/opt/dbt20-drivers /opt/dbt20/bin/dbt debug --profiles-dir . >/dev/null 2>&1 || true) \
    && find /opt/dbt20-drivers -name 'libadbc_driver_clickhouse-0.1.1.so' | grep -q . \
    && cd / && rm -rf /tmp/drv
# dbt v2's Snowflake driver, for the 2.0 line and the 2.1 beta: `dbt debug` against a
# placeholder Snowflake profile downloads it without reaching any account.
RUN for env in dbt20 dbt21; do \
      mkdir -p /tmp/drv && cd /tmp/drv \
      && printf 'name: drv\nversion: "1.0"\nprofile: drv\n' > dbt_project.yml \
      && printf 'drv:\n  target: d\n  outputs:\n    d:\n      type: snowflake\n      account: placeholder\n      user: u\n      password: p\n      role: r\n      warehouse: w\n      database: d\n      schema: s\n' > profiles.yml \
      && (XDG_CACHE_HOME=/opt/$env-drivers /opt/$env/bin/dbt debug --profiles-dir . >/dev/null 2>&1 || true) \
      && find /opt/$env-drivers -name 'libadbc_driver_snowflake-*.so' | grep -q . \
      && cd / && rm -rf /tmp/drv || exit 1; \
    done
# dbt-autofix, dbt Labs' upgrade helper, in its own environment, for the
# upgrade journeys' autofix steps (dbt-autofix deprecations / packages).
RUN python -m venv /opt/autofix && /opt/autofix/bin/pip install --no-cache-dir "dbt-autofix==0.22.6" \
    && ln -s /opt/autofix/bin/dbt-autofix /usr/local/bin/dbt-autofix && dbt-autofix --help >/dev/null

# The journey projects, pinned by commit. One clone per journey source.
WORKDIR /projects
RUN git clone https://github.com/dbt-labs/jaffle-shop-classic.git \
    && git -C jaffle-shop-classic checkout fd7bfacae4f497ff044a6a0275268676bf1b64c3
RUN git clone https://github.com/dbt-labs/jaffle-shop.git \
    && git -C jaffle-shop checkout 7be2c5838dbdeca8e915d4e46db70e910753d7f6
# The observability journey: jaffle-shop-classic plus Elementary's dbt package,
# per Elementary's quickstart (packages.yml + the elementary schema). Kept as a
# separate project dir so the plain first-project journey stays untouched.
RUN cp -r jaffle-shop-classic jaffle-elementary \
    && printf 'packages:\n  - package: elementary-data/elementary\n    version: 0.26.1\n' > jaffle-elementary/packages.yml \
    && python3 - <<'PY'
import yaml
p = "/projects/jaffle-elementary/dbt_project.yml"
d = yaml.safe_load(open(p))
d.setdefault("models", {})["elementary"] = {"+schema": "elementary"}
d["flags"] = {"require_explicit_package_overrides_for_builtin_materializations": False}
yaml.safe_dump(d, open(p, "w"), sort_keys=False)
PY
# The incremental-models and snapshots journeys: jaffle-shop-classic plus one
# added model / snapshot, per dbt's docs.
COPY recipe/overlays/incremental /tmp/overlay-incremental
COPY recipe/overlays/snapshots /tmp/overlay-snapshots
RUN cp -r jaffle-shop-classic jaffle-incremental && cp -r /tmp/overlay-incremental/. jaffle-incremental/ \
    && cp -r jaffle-shop-classic jaffle-snapshots && cp -r /tmp/overlay-snapshots/. jaffle-snapshots/

# The oracle and the method (journeys, subjects, reports) it loads with --root.
COPY recipe/oracle /oracle
COPY journeys /journeys/journeys
COPY subjects /journeys/subjects
COPY reports /journeys/reports

RUN mkdir -p /runner
ENV PYTHONPATH=/oracle PYTHONDONTWRITEBYTECODE=1 DBT_PROFILES_DIR=/runner
WORKDIR /oracle
ENTRYPOINT ["/oracle/oracle"]
