# The dbt runner: dbt-core 1.x + the postgres adapter, with the journey projects
# cloned at pinned commits. dbt 2 refuses the postgres adapter, so the version
# is pinned to 1.x (the path every Postgres-compatible product is on today).
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates postgresql-client \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir "dbt-core==1.12.8" "dbt-postgres==1.11.0"

WORKDIR /projects
# jaffle_shop-classic (journey: first-project), pinned.
RUN git clone https://github.com/dbt-labs/jaffle-shop-classic.git \
    && git -C jaffle-shop-classic checkout fd7bfacae4f497ff044a6a0275268676bf1b64c3

COPY recipe/runner/entrypoint.sh /runner/entrypoint.sh
RUN chmod +x /runner/entrypoint.sh
ENV DBT_PROFILES_DIR=/runner
