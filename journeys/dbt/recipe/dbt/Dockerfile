# One exact set of dbt versions, for the platform cells whose dbt track pins this image (runner.dbt_images).
# Built, pushed and pinned by build-image.sh. dbt lives in /opt/dbt, apart from the packages the oracle reads
# results with (readers.txt). There is no `dbt` on PATH: a runner that doesn't know these images fails, never
# runs another dbt. The oracle's code isn't here: the platform mounts it at /oracle, as in the runner image.
FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY recipe/dbt/readers.txt /tmp/readers.txt
RUN pip install --no-cache-dir -r /tmp/readers.txt
# dbt-autofix, for the upgrade journeys' steps, in its own environment as in the runner image.
RUN python -m venv /opt/autofix && /opt/autofix/bin/pip install --no-cache-dir "dbt-autofix==0.22.6" \
    && ln -s /opt/autofix/bin/dbt-autofix /usr/local/bin/dbt-autofix && dbt-autofix --help >/dev/null
COPY recipe/overlays /tmp/recipe/overlays
COPY recipe/features /tmp/recipe/features
COPY recipe/projects.sh /tmp/projects.sh
RUN sh /tmp/projects.sh /tmp/recipe
# What differs between images comes last, so they share every layer above.
COPY recipe/dbt/install.sh /tmp/install.sh
ARG PACKAGES
ARG DRIVERS=""
RUN sh /tmp/install.sh "$PACKAGES" "$DRIVERS"
RUN mkdir -p /runner
ENV PYTHONPATH=/oracle PYTHONDONTWRITEBYTECODE=1 DBT_PROFILES_DIR=/runner
WORKDIR /oracle
ENTRYPOINT ["/oracle/oracle"]
