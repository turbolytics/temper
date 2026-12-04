"""The per-run verdict: a pure function of (exit code, answer-key comparison).

No wall-clock, no randomness. A step that exits non-zero stops the journey; a
step that exits 0 but whose answer key differs is a wrong result and the journey
continues. Steps after a stop are not reached.
"""
from dataclasses import dataclass
from typing import List, Optional

from journeys.compare import Comparison

PASSED = "passed"
WRONG_RESULT = "wrong result"
STOPPED = "stopped"
NOT_REACHED = "not reached"
SKIPPED = "skipped"  # a step limited to other subjects: never run here


def step_outcome(exit_code: int, comparison: Optional[Comparison]) -> str:
    if exit_code != 0:
        return STOPPED
    if comparison is not None and not comparison.equal:
        return WRONG_RESULT
    return PASSED


@dataclass
class JourneyResult:
    ending: str
    steps: List[str]


def journey_outcome(step_outcomes: List[Optional[str]]) -> JourneyResult:
    for i, outcome in enumerate(step_outcomes):
        if outcome == STOPPED:
            steps = list(step_outcomes[: i + 1]) + [NOT_REACHED] * (len(step_outcomes) - i - 1)
            return JourneyResult(ending=f"stopped at step {i + 1}", steps=steps)
    steps = list(step_outcomes)
    if WRONG_RESULT in steps:
        return JourneyResult(ending="completed with wrong results", steps=steps)
    return JourneyResult(ending="completed", steps=steps)
