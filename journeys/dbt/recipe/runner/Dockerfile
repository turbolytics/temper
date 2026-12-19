# The Snowflake driver parity clients that need a build (client.snowflake_drivers): each is
# compiled in its own stage, so the runner carries only the runtimes, not the toolchains. Go 1.27: the
# Go client also speaks Trino (trino-go-client v1.6.0 needs it), though the Starburst drivers run from
# their own images (client.toolchain_images), not from this one.
FROM golang:1.27 AS client-go
WORKDIR /src
COPY recipe/clients/go/ .
RUN CGO_ENABLED=0 go build -o /out/client .

FROM eclipse-temurin:21-jdk AS client-jdbc
WORKDIR /src
# snowflake-jdbc 4.4.2 from Maven Central, pinned by SHA-256 (its SHA-1 matches Maven's).
RUN curl -fsSL -o /tmp/snowflake-jdbc.jar https://repo1.maven.org/maven2/net/snowflake/snowflake-jdbc/4.4.2/snowflake-jdbc-4.4.2.jar \
    && echo "8dcc192a7d5452f29c49a21d2f4e347ec3591fb138345ce9a00f15cafb67d2f8  /tmp/snowflake-jdbc.jar" | sha256sum -c - \
    && mkdir -p /out && mv /tmp/snowflake-jdbc.jar /out/snowflake-jdbc.jar
# snowflake-jdbc 5.0.0, the Universal Core line, ships as snowflake-jdbc-native-all: one jar holding the
# native core for every platform. Pinned the same way. The one Client.class runs on both jars. The driver
# unpacks its native core into java.io.tmpdir and loads it from there, which fails on a noexec /tmp (the
# platform's tmpfs), so this build's own platform's core is unpacked here and named by jdbc.library.path.
RUN curl -fsSL -o /tmp/snowflake-jdbc.jar https://repo1.maven.org/maven2/net/snowflake/snowflake-jdbc-native-all/5.0.0/snowflake-jdbc-native-all-5.0.0.jar \
    && echo "708668eae2aa01c0a4a5b57a193cdeafef591a3e007536a826b9052bfc864160  /tmp/snowflake-jdbc.jar" | sha256sum -c - \
    && mkdir -p /out/jdbc5 && mv /tmp/snowflake-jdbc.jar /out/jdbc5/snowflake-jdbc.jar \
    && lib="net/snowflake/client/internal/unicore/native/linux-$(uname -m)-gnu/libjdbc_bridge.so" \
    && cd /tmp && jar xf /out/jdbc5/snowflake-jdbc.jar "$lib" && mv "/tmp/$lib" /out/jdbc5/libjdbc_bridge.so
COPY recipe/clients/jdbc/Client.java .
RUN javac -d /out -cp /out/snowflake-jdbc.jar Client.java

FROM mcr.microsoft.com/dotnet/sdk:8.0 AS client-dotnet
WORKDIR /src
COPY recipe/clients/dotnet/ .
RUN dotnet publish -c Release -o /out --nologo -v q

FROM node:22-slim AS client-nodejs
WORKDIR /out
COPY recipe/clients/nodejs/package.json recipe/clients/nodejs/package-lock.json recipe/clients/nodejs/client.js ./
RUN npm ci --omit=dev --no-audit --no-fund --loglevel=error

# The stand-ins Supabase's own wrapper CI runs (supabase/wrappers wrappers/.ci/docker-compose-native.yaml),
# for the Supabase matrix's wrappers row: stripe-mock, pinned by digest.
FROM stripe/stripe-mock:v0.188.0@sha256:53d0f3a486c949e48d9df08903cb0d6b9a9348e6438d24e4dd8d429ca2a31775 AS stripe-mock

# The Supabase partner projects (runner.app), from journeys/supabase/projects, which the build reaches
# as its second context, "supabase". The Next.js quickstart is Vercel's with-supabase example at a
# pinned vercel/next.js commit, as `npx create-next-app -e with-supabase` copies it, with our lock
# file and files on top. Each project's dependencies are installed here: a cell has no internet.
FROM node:22-slim AS supabase-apps
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /apps
RUN git init -q /tmp/next && cd /tmp/next && git remote add origin https://github.com/vercel/next.js.git \
    && git sparse-checkout set --no-cone /examples/with-supabase \
    && git fetch -q --depth 1 --filter=blob:none origin 182cefc601a78d812dc4f3dcaf43f1883c7fbdf4 \
    && git checkout -q FETCH_HEAD && mv examples/with-supabase /apps/nextjs-quickstart && rm -rf /tmp/next
COPY --from=supabase projects/ /apps/
RUN for d in nextjs-quickstart prisma third-party-auth tools drizzle wrappers pgvector; do \
      (cd $d && npm ci --no-audit --no-fund --loglevel=error) || exit 1; \
    done
# Prisma's CLI copies its query engine into node_modules/prisma on first use, from a cache in the
# building user's home, or from the internet. A cell has neither, so generate once here, then remove
# what it generated: every run generates its own client.
RUN cd prisma && DATABASE_URL=postgres://build:build@localhost:5432/build CHECKPOINT_DISABLE=1 npx prisma generate >/dev/null \
    && rm -rf generated && ls node_modules/prisma/libquery_engine-*.so.node
# Transformers.js downloads a model on first use, into its cache under node_modules: download Supabase/gte-small
# here, the model Supabase's vector columns guide uses.
RUN cd pgvector && node -e "import('@huggingface/transformers').then(m => m.pipeline('feature-extraction', 'Supabase/gte-small'))" \
    && find node_modules/@huggingface/transformers/.cache -name '*.onnx' | grep -q .
# firebase-tools downloads its Firestore emulator into $HOME/.cache on first use; download it here, into the
# home stand-ins/serve.mjs gives it.
RUN cd wrappers && HOME=/apps/wrappers/.firebase-home npx firebase setup:emulators:firestore >/dev/null \
    && ls .firebase-home/.cache/firebase/emulators/ | grep -q firestore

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
# dbt-trino and dbt-spark for the warehouse matrix's Trino and Spark subjects, run with
# dbt v1. dbt-spark's pyhive extra brings PyHive and thrift for the Thrift Server.
RUN pip install --no-cache-dir "dbt-trino==1.12.0" "dbt-spark[pyhive]==1.11.1" \
    && python -c "import trino, pyhive.hive; import dbt.adapters.trino, dbt.adapters.spark"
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
# The warehouse matrix's feature checks (journeys/feature-*.yml): one small dbt project each,
# with the rows each model should produce committed in its expected/ folder.
COPY recipe/features /projects/features

# The Snowflake driver parity clients (client.snowflake_drivers): one per column, all speaking the
# client protocol, each reached through /clients/bin/<column>. The build fails unless every client
# reports its pinned version.
COPY --from=eclipse-temurin:21-jre /opt/java/openjdk /opt/java/openjdk
COPY --from=mcr.microsoft.com/dotnet/runtime:8.0 /usr/share/dotnet /usr/share/dotnet
COPY --from=node:22-slim /usr/local/bin/node /usr/local/bin/node
# npm and npx, for the Supabase projects' steps (`npm run build`, `npx prisma ...`).
COPY --from=node:22-slim /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx
ENV JAVA_HOME=/opt/java/openjdk DOTNET_ROOT=/usr/share/dotnet DOTNET_CLI_TELEMETRY_OPTOUT=1 \
    PATH=/opt/java/openjdk/bin:/usr/share/dotnet:$PATH
# The Snowflake ODBC driver 3.22.0 (the stable line; 4.x is the Universal Core) under unixODBC, pinned
# by SHA-256 for each architecture. Snowflake publishes no checksum, so these are the hashes of the
# packages as first downloaded on 2026-12-12.
RUN apt-get update && apt-get install -y --no-install-recommends unixodbc libstdc++6 curl \
    && arch="$(dpkg --print-architecture)" \
    && case "$arch" in \
         arm64) f=linuxaarch64/3.22.0/snowflake-odbc-3.22.0.aarch64.deb; sum=3354ce5a02ab4553065854ed24243e53e55596178d7f654370043c638fe65ab5;; \
         amd64) f=linux/3.22.0/snowflake-odbc-3.22.0.x86_64.deb; sum=8b309333f3f95ffde48763b7a8dc5e42c703a06df01f07f7cc87b9c149fdbea5;; \
         *) echo "no Snowflake ODBC driver for $arch"; exit 1;; \
       esac \
    && curl -fsSL -o /tmp/snowflake-odbc.deb "https://sfc-repo.snowflakecomputing.com/odbc/$f" \
    && echo "$sum  /tmp/snowflake-odbc.deb" | sha256sum -c - \
    && apt-get install -y --no-install-recommends /tmp/snowflake-odbc.deb \
    && rm -f /tmp/snowflake-odbc.deb && rm -rf /var/lib/apt/lists/*
# The Snowflake ODBC driver 4.5.0, built on the Universal Core, beside 3.22.0. Its .deb replaces 3.x, so
# this is its tarball (it unpacks to /usr/lib64/snowflake/odbc, apart from 3.x's /usr/lib/snowflake/odbc),
# registered under its own name. Pinned like 3.22.0, by the hashes first downloaded on 2026-12-12.
RUN arch="$(dpkg --print-architecture)" \
    && case "$arch" in \
         arm64) f=linuxaarch64/4.5.0/snowflake-odbc-4.5.0.aarch64.tar.gz; sum=2c66a4cb07e0977b249c3b276358f88ad5ae5db390fb55bb3b443ec3cb1bf7f0;; \
         amd64) f=linux/4.5.0/snowflake-odbc-4.5.0.x86_64.tar.gz; sum=9c92597d967c007e3b6f7c499c1f825fc4eb35cb886bd4a1583b3828e1b4089a;; \
         *) echo "no Snowflake ODBC driver 4 for $arch"; exit 1;; \
       esac \
    && curl -fsSL -o /tmp/snowflake-odbc4.tar.gz "https://sfc-repo.snowflakecomputing.com/odbc/$f" \
    && echo "$sum  /tmp/snowflake-odbc4.tar.gz" | sha256sum -c - \
    && tar xzf /tmp/snowflake-odbc4.tar.gz -C / && rm -f /tmp/snowflake-odbc4.tar.gz \
    && printf '[Snowflake ODBC 4]\nDescription=Snowflake ODBC 4.5.0\nDriver=/usr/lib64/snowflake/odbc/lib/libsfodbc.so\n' > /tmp/odbc4.ini \
    && odbcinst -i -d -f /tmp/odbc4.ini && rm -f /tmp/odbc4.ini
RUN pip install --no-cache-dir "snowflake-connector-python==5.4.0" "adbc-driver-snowflake[dbapi]==1.11.0" "pyodbc==5.5.0" && python -c "import pyarrow; print('pyarrow', pyarrow.__version__)"
COPY recipe/clients/python /clients/python
COPY --from=client-go /out/client /clients/go/client
COPY --from=client-jdbc /out /clients/jdbc
COPY --from=client-dotnet /out /clients/dotnet
COPY --from=client-nodejs /out /clients/nodejs
COPY --from=supabase-apps /apps /projects/supabase
# The Django and SQLAlchemy project's own environment, beside it, as node_modules is beside each Node project.
COPY --from=supabase projects/django-sqlalchemy /projects/supabase/django-sqlalchemy
RUN python -m venv /projects/supabase/django-sqlalchemy/.venv \
    && /projects/supabase/django-sqlalchemy/.venv/bin/pip install --no-cache-dir -q -r /projects/supabase/django-sqlalchemy/requirements.txt \
    && /projects/supabase/django-sqlalchemy/.venv/bin/python -c "import django, sqlalchemy, psycopg; print(django.__version__, sqlalchemy.__version__, psycopg.__version__)"
COPY --from=stripe-mock /bin/stripe-mock /opt/stand-ins/stripe-mock
# One wrapper per column. JDBC runs with the flag Snowflake's docs give for Java 16 and later.
RUN mkdir -p /clients/bin \
    && for d in connector adbc odbc; do n=$d; [ $d = connector ] && n=python-connector; \
         printf '#!/bin/sh\nexec python /clients/python/client.py --driver %s "$@"\n' "$d" > /clients/bin/$n; done \
    && printf '#!/bin/sh\nexec node /clients/nodejs/client.js "$@"\n' > /clients/bin/nodejs \
    && printf '#!/bin/sh\nexec /clients/go/client "$@"\n' > /clients/bin/go \
    && printf '#!/bin/sh\nexec java --add-opens=java.base/java.nio=ALL-UNNAMED -cp /clients/jdbc/snowflake-jdbc.jar:/clients/jdbc Client "$@"\n' > /clients/bin/jdbc \
    && printf '#!/bin/sh\nexec java --add-opens=java.base/java.nio=ALL-UNNAMED -Djdbc.library.path=/clients/jdbc/jdbc5/libjdbc_bridge.so -cp /clients/jdbc/jdbc5/snowflake-jdbc.jar:/clients/jdbc Client "$@"\n' > /clients/bin/jdbc5 \
    && printf '#!/bin/sh\nSNOWFLAKE_ODBC_DRIVER="Snowflake ODBC 4" SNOWFLAKE_ODBC_VERSION=4.5.0 exec python /clients/python/client.py --driver odbc "$@"\n' > /clients/bin/odbc4 \
    && printf '#!/bin/sh\nexec dotnet /clients/dotnet/Client.dll "$@"\n' > /clients/bin/dotnet \
    && chmod +x /clients/bin/* \
    && check() { got="$(/clients/bin/$1 --version 2>/dev/null)"; [ "$got" = "$2" ] || { echo "$1 reports '$got', expected '$2'"; exit 1; }; } \
    && check python-connector "snowflake-connector-python 5.4.0" && check adbc "adbc-driver-snowflake 1.11.0" \
    && check odbc "snowflake-odbc 3.22.0" && check nodejs "snowflake-sdk 3.5.0" && check go "gosnowflake 2.4.1" \
    && check jdbc "snowflake-jdbc 4.4.2" && check dotnet "Snowflake.Data 6.6.0" \
    && check jdbc5 "snowflake-jdbc 5.0.0" && check odbc4 "snowflake-odbc 4.5.0" \
    && odbcinst -q -d | grep -qx '\[Snowflake ODBC 4\]' && odbcinst -q -d | grep -qx '\[SnowflakeDSIIDriver\]' \
    && python -c "import ctypes; ctypes.CDLL('/usr/lib64/snowflake/odbc/lib/libsfodbc.so')"

# The oracle and the method (journeys, subjects, reports) it loads with --root.
COPY recipe/oracle /oracle
COPY journeys /journeys/journeys
COPY subjects /journeys/subjects
COPY reports /journeys/reports

RUN mkdir -p /runner
ENV PYTHONPATH=/oracle PYTHONDONTWRITEBYTECODE=1 DBT_PROFILES_DIR=/runner
WORKDIR /oracle
ENTRYPOINT ["/oracle/oracle"]
