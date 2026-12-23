"""What the server received: a Trino cell's query history, kept as evidence (server-queries.log).

A driver's own output can only repeat the server's error. The server's history shows what the driver
actually sent: Starburst ODBC wraps each statement as {"query": ..., "preparedStatements": ...}, which
open-source Trino reads as SQL. Judge calls save() before it drops the schema. The server is the cell's
own, and Trino keeps every query younger than query.min-expire-age (15 minutes), so the history is this
cell's, whole. Reading it never changes the cell's outcome: a failure is a line in the file.
Design: docs/specs/2026-12-23-server-queries-design.md in temper-platform.
"""
import json
import os
import re
import urllib.request
from typing import Dict, List, Sequence

from journeys.run import _redact

NAME = "server-queries.log"
SOURCE = "temper-judge"  # this module's connection, left out of what it writes
COLUMNS = ("query_id", "state", "error_type", "error_code", "source", "created", "query")
QUERY_MAX = 4_000
ERROR_MAX = 500
FILE_MAX = 64_000
STARTING = "SERVER_STARTING_UP"  # the health check's probes while the server came up: no driver sent them
QUERY_ID = re.compile(r"[0-9a-z_]{1,64}")


def _connect(cp: dict):
    import trino

    return trino.dbapi.connect(host=cp["host"], port=cp["port"], user=cp["user"], catalog=cp["catalog"],
                               source=SOURCE, legacy_primitive_types=True)


def _failure_message(cp: dict, query_id: str) -> str:
    """The server's own words for a failed query (GET /v1/query/<id>), or "" when it can't say."""
    if not QUERY_ID.fullmatch(query_id or ""):
        return ""
    req = urllib.request.Request(f"http://{cp['host']}:{cp['port']}/v1/query/{query_id}",
                                 headers={"X-Trino-User": cp["user"]})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            info = json.loads(r.read(4 * 1024 * 1024))
        return str(((info.get("failureInfo") or {}).get("message")) or "")
    except Exception:  # noqa: BLE001 - best effort: the query and its error code still show
        return ""


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[:limit]} [{len(text) - limit} more characters]"


def render(rows: List[dict], messages: Dict[str, str], starting: int = 0) -> str:
    """The queries as text, in the order the server received them, within FILE_MAX. ``starting``: how many
    readiness checks from before the server was up were left out."""
    left_out = f" ({starting} readiness check{'' if starting == 1 else 's'} from before it was up left out)" \
        if starting else ""
    head = f"What the server received: {len(rows)} quer{'y' if len(rows) == 1 else 'ies'}, oldest first{left_out}.\n"
    blocks: List[str] = []
    size = len(head)
    for i, r in enumerate(rows):
        status = "  ".join(x for x in (str(r.get("state") or ""),
                                         " ".join(str(v) for v in (r.get("error_type"), r.get("error_code")) if v))
                           if x)
        lines = [f"{r.get('created') or ''}  {status}" + (f"  ({r['source']})" if r.get("source") else "")]
        lines += ["  " + line for line in _cut(str(r.get("query") or ""), QUERY_MAX).splitlines() or [""]]
        message = messages.get(r.get("query_id") or "", "")
        if message:
            lines.append("  error: " + _cut(message, ERROR_MAX).replace("\n", "\n  "))
        block = "\n".join(lines) + "\n"
        if size + len(block) > FILE_MAX:
            blocks.append(f"[{len(rows) - i} more queries not shown: the 64 KB limit]\n")
            break
        blocks.append(block)
        size += len(block)
    return head + "\n" + "\n".join(blocks)


def save(cp: dict, out: str, secrets: Sequence[str]) -> None:
    """Write server-queries.log to the evidence folder. Never raises."""
    try:
        conn = _connect(cp)
        try:
            cur = conn.cursor()
            cur.execute(f"SELECT {', '.join(COLUMNS)} FROM system.runtime.queries ORDER BY created")
            rows = [dict(zip(COLUMNS, row)) for row in cur.fetchall()]
        finally:
            conn.close()
        rows = [r for r in rows if r.get("source") != SOURCE]
        kept = [r for r in rows if r.get("error_code") != STARTING]
        messages = {r["query_id"]: _failure_message(cp, r["query_id"]) for r in kept if r.get("state") == "FAILED"}
        text = render(kept, messages, starting=len(rows) - len(kept))
    except Exception as e:  # noqa: BLE001 - evidence, never the cell's outcome
        text = f"Couldn't read the server's query history: {type(e).__name__}: {e}"[:500] + "\n"
    try:
        with open(os.path.join(out, NAME), "w") as fh:
            fh.write(_redact(text, list(secrets)))
    except OSError:
        pass
