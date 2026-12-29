#!/bin/sh
# The dbt journeys' projects, pinned by commit, into /projects: one clone per journey source. The runner image
# and the dbt images (recipe/dbt) both run this, so a cell reads the same project in either.
#
#   projects.sh <recipe>    where <recipe> holds overlays/ and features/
#
# Needs git, and a python3 with PyYAML.
set -eu
recipe="${1:?usage: projects.sh <recipe>}"
mkdir -p /projects
cd /projects
git clone https://github.com/dbt-labs/jaffle-shop-classic.git
git -C jaffle-shop-classic checkout fd7bfacae4f497ff044a6a0275268676bf1b64c3
git clone https://github.com/dbt-labs/jaffle-shop.git
git -C jaffle-shop checkout 7be2c5838dbdeca8e915d4e46db70e910753d7f6
# The observability journey: jaffle-shop-classic plus Elementary's dbt package,
# per Elementary's quickstart (packages.yml + the elementary schema). Kept as a
# separate project dir so the plain first-project journey stays untouched.
cp -r jaffle-shop-classic jaffle-elementary
printf 'packages:\n  - package: elementary-data/elementary\n    version: 0.26.1\n' > jaffle-elementary/packages.yml
python3 - <<'PY'
import yaml
p = "/projects/jaffle-elementary/dbt_project.yml"
d = yaml.safe_load(open(p))
d.setdefault("models", {})["elementary"] = {"+schema": "elementary"}
d["flags"] = {"require_explicit_package_overrides_for_builtin_materializations": False}
yaml.safe_dump(d, open(p, "w"), sort_keys=False)
PY
# The incremental-models and snapshots journeys: jaffle-shop-classic plus one
# added model / snapshot, per dbt's docs.
cp -r jaffle-shop-classic jaffle-incremental
cp -r "$recipe/overlays/incremental/." jaffle-incremental/
cp -r jaffle-shop-classic jaffle-snapshots
cp -r "$recipe/overlays/snapshots/." jaffle-snapshots/
# The warehouse matrix's feature checks (journeys/feature-*.yml): one small dbt project each,
# with the rows each model should produce committed in its expected/ folder.
cp -r "$recipe/features" features
