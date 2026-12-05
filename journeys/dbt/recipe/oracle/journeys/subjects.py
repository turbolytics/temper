"""Load a subject: an engine in a deployment, driven by a toolchain.

The id is a compound key (``postgres.local``, ``postgres.local.dbt2``,
``snowflake``) taken from the file, matching the repo's convention. Each subject
is self-describing: how to reach the deployment (``connect``), which adapter
drives it, and how a clean run is isolated (``fresh``/``teardown``). Nothing in
the oracle, the verdict or the report reads these fields; only the runner does.
"""
from dataclasses import dataclass, field
from typing import Optional

import yaml


@dataclass
class Subject:
    id: str
    adapter: str
    label: str
    connect: dict = field(default_factory=dict)
    fresh: dict = field(default_factory=dict)
    teardown: Optional[dict] = None
    dbt_core: Optional[str] = None
    # The dbt executable this subject runs with: "dbt" (v1, on PATH) unless the
    # subject names another, e.g. dbt v2 in its own environment.
    dbt_bin: str = "dbt"
    # What this column is expected to do, declared up front, e.g. {"outcome":
    # "stopped", "why": "..."}: dbt v2 on a v1 project nobody has upgraded. A
    # cell whose result matches is shown as expected; one that does not is not.
    expect: Optional[dict] = None


def load_subject(path: str) -> Subject:
    with open(path) as fh:
        doc = yaml.safe_load(fh)
    return Subject(
        id=doc["id"],
        adapter=doc["adapter"],
        label=doc.get("label", doc["id"]),
        connect=doc.get("connect", {}),
        fresh=doc.get("fresh", {}),
        teardown=doc.get("teardown"),
        dbt_core=doc.get("dbt_core"),
        dbt_bin=doc.get("dbt_bin", "dbt"),
        expect=doc.get("expect"),
    )
