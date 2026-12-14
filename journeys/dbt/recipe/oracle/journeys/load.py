"""Load a journey file into typed steps, enforcing attribution.

A journey is an ordered list of phases, each an ordered list of steps. Every
step carries the command as the source prints it (``quote``), the source URL
and the date read. A step missing any of the three does not ship: attribution
is a contract, not a convenience.
"""
from dataclasses import dataclass, field
from typing import List, Optional

import yaml


class AttributionError(ValueError):
    """A step is missing quote, source or read."""


@dataclass
class Step:
    cmd: List[str]
    quote: str
    source: str
    read: str
    answer_key: Optional[List[str]] = None
    # What this step does, in plain words, for the report's walkthrough.
    does: Optional[str] = None
    # Subject ids this step runs on; None means every subject. A step limited to
    # some subjects (an upgrade tool, say) is skipped, never run, on the others.
    only: Optional[List[str]] = None
    # A feature check's parts (journeys.parts). keep_going: a non-zero exit that still
    # wrote run_results.json doesn't stop the journey; each errored model is its part's
    # result. part + expect ("succeeds" or "fails"): the step is one part, holding when
    # the command's exit matches, and never stops the journey.
    keep_going: bool = False
    part: Optional[str] = None
    expect: Optional[str] = None
    # needs: another part this one only means something after; when that part didn't
    # hold, this one is recorded as not run instead of running (an insert into a table
    # that was never built fails for the wrong reason).
    needs: Optional[str] = None
    # expect_error: a pattern (a Python regex) the failure must match for a part that expects
    # to fail, such as a constraint violation, so a lost connection never counts as enforced.
    expect_error: Optional[str] = None


def applies(step: "Step", subject) -> bool:
    """Whether a step runs on this subject."""
    return not step.only or subject.id in step.only


@dataclass
class Phase:
    id: str
    steps: List[Step] = field(default_factory=list)


@dataclass
class Journey:
    id: str
    name: str
    source: str
    commit: str
    phases: List[Phase] = field(default_factory=list)
    # Where the runner checked this journey's project out, when it is not the
    # source repo's basename (e.g. a source project plus an added package).
    project: Optional[str] = None
    # Why this journey matters to a new user, shown above its walkthrough.
    why: Optional[str] = None
    # What each run compares with: "reference" (the answer-key subject's build) or
    # "expected" (rows committed in the project, journeys.expected_answer_key).
    answer_key: str = "reference"


def _step(phase_id: str, raw: dict) -> Step:
    for required in ("quote", "source", "read"):
        if not raw.get(required):
            raise AttributionError(
                f"phase {phase_id!r}: step {raw.get('cmd')!r} lacks {required!r}"
            )
    answer_key = raw.get("answer_key")
    if raw.get("expect") is not None and not raw.get("part"):
        raise ValueError(f"phase {phase_id!r}: step {raw.get('cmd')!r} has expect but no part")
    if raw.get("expect_error") and raw.get("expect") != "fails":
        raise ValueError(f"phase {phase_id!r}: step {raw.get('cmd')!r}: expect_error needs expect: fails")
    if raw.get("needs") and not raw.get("part"):
        raise ValueError(f"phase {phase_id!r}: step {raw.get('cmd')!r} has needs but no part")
    if raw.get("part") and raw.get("expect") not in ("succeeds", "fails"):
        raise ValueError(f"phase {phase_id!r}: step {raw.get('cmd')!r}: expect must be succeeds or fails")
    return Step(
        cmd=list(raw["cmd"]),
        quote=str(raw["quote"]),
        source=str(raw["source"]),
        read=str(raw["read"]),
        answer_key=list(answer_key) if answer_key else None,
        does=raw.get("does"),
        only=list(raw["only"]) if raw.get("only") else None,
        keep_going=bool(raw.get("keep_going", False)),
        part=raw.get("part") or None,
        expect=raw.get("expect"),
        needs=raw.get("needs") or None,
        expect_error=raw.get("expect_error") or None,
    )


def load_journey(path: str) -> Journey:
    with open(path) as fh:
        doc = yaml.safe_load(fh)
    phases = [
        Phase(id=p["id"], steps=[_step(p["id"], s) for s in p["steps"]])
        for p in doc["phases"]
    ]
    return Journey(
        id=doc["id"],
        name=doc.get("name", doc["id"]),
        source=doc["source"],
        commit=doc["commit"],
        phases=phases,
        project=doc.get("project"),
        why=doc.get("why"),
        answer_key=_answer_key(doc.get("answer_key")),
    )


def _answer_key(value) -> str:
    value = value or "reference"
    if value not in ("reference", "expected"):
        raise ValueError(f"answer_key must be reference or expected, not {value!r}")
    return value
