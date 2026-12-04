# The runner: dbt-core 1.x + the postgres adapter + the journeys oracle, on one
# image. The oracle runs here, inside the Compose network, so it reaches each
# subject by its service name and drives dbt as a local subprocess. dbt 2
# refuses the postgres adapter, so the version is pinned to 1.x.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates postgresql-client \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir "dbt-core==1.12.8" "dbt-postgres==1.11.0" "psycopg[binary]==3.3.9" "PyYAML==6.0.3"

# The journey projects, pinned by commit. One clone per journey source.
WORKDIR /projects
RUN git clone https://github.com/dbt-labs/jaffle-shop-classic.git \
    && git -C jaffle-shop-classic checkout fd7bfacae4f497ff044a6a0275268676bf1b64c3

# The oracle and the method (journeys, subjects, reports) it loads with --root.
COPY recipe/oracle /oracle
COPY journeys /journeys/journeys
COPY subjects /journeys/subjects
COPY reports /journeys/reports

RUN mkdir -p /runner
ENV PYTHONPATH=/oracle PYTHONDONTWRITEBYTECODE=1 DBT_PROFILES_DIR=/runner
WORKDIR /oracle
ENTRYPOINT ["/oracle/oracle"]
