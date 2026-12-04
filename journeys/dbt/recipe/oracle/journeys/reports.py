"""Load a report manifest: a named group of subjects over the shared journeys.

Two manifests give two separate reports from the same journey corpus. The
row-level answer key is a property of the report, not of a subject: the
Postgres-compatible report names ``postgres.local``; a warehouse report sets it
to null, so its verdict leans on step success and the project's own dbt tests.
"""
from dataclasses import dataclass, field
from typing import List, Optional

import yaml


@dataclass
class Report:
    id: str
    title: str
    answer_key: Optional[str] = None
    subjects: List[str] = field(default_factory=list)
    # The journeys this report shows, in the order a reader should meet them.
    # Empty means every committed journey, in file-name order.
    journeys: List[str] = field(default_factory=list)


def load_report(path: str) -> Report:
    with open(path) as fh:
        doc = yaml.safe_load(fh)
    return Report(
        id=doc["id"],
        title=doc["title"],
        answer_key=doc.get("answer_key"),
        subjects=list(doc.get("subjects", [])),
        journeys=list(doc.get("journeys", [])),
    )
