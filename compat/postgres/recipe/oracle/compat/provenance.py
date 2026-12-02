"""What wrote a ledger. Each stage that writes `outcomes.jsonl` (the replay
and pass 2's merge) appends a line to `provenance.jsonl`: the stage, the
temper commit, the method version, the time and the ledger's sha256. A
ledger whose sha256 doesn't match the last line was changed outside the
pipeline, and the report refuses it."""
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

FILE = "provenance.jsonl"


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def lines(ledger: Path, subject: str) -> list:
    p = Path(ledger) / subject / FILE
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]


def record(ledger: Path, subject: str, stage: str) -> None:
    """Append this stage's line, with the sha256 of the ledger it just wrote."""
    from compat.report import method_version
    d = Path(ledger) / subject
    line = {"stage": stage, "commit": os.environ.get("TEMPER_COMMIT") or "unknown",
            "method": method_version() or "unknown",
            "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "sha256": _sha(d / "outcomes.jsonl")}
    with open(d / FILE, "a") as f:
        f.write(json.dumps(line) + "\n")


def last(ledger: Path, subject: str, stage: str | None = None) -> dict | None:
    """The last line, or the last line of one stage."""
    found = [l for l in lines(ledger, subject) if stage is None or l["stage"] == stage]
    return found[-1] if found else None


def verify(ledger: Path, subject: str) -> dict | None:
    """The last provenance line when the ledger matches it. None for a ledger
    without provenance (method 1.2 or older). Exits naming the stage to rerun
    when the ledger changed after that stage wrote it."""
    line = last(ledger, subject)
    if line is None:
        return None
    path = Path(ledger) / subject / "outcomes.jsonl"
    if _sha(path) != line["sha256"]:
        raise SystemExit(f"{path} changed after the {line['stage']} stage wrote it at {line['at']}: "
                         f"rerun the {line['stage']} stage")
    return line
