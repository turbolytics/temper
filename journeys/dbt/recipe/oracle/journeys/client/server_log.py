"""What the server received: a Trino cell's query history, kept as evidence (server-queries.log).

A driver's own output can only repeat the server's error. The server's history shows what the driver
actually sent: Starburst ODBC wraps each statement as {"query": ..., "preparedStatements": ...}, which
open-source Trino reads as SQL. Judge calls save() before it drops the schema. The server is the cell's
own, so its history holds no other cell's queries. Trino keeps every query younger than
query.min-expire-age (15 minutes by default), so a cell that runs longer can lose its oldest ones.

Reading it never changes the cell's outcome: save() never raises, and a failure is a line in the file.
Secrets are redacted before anything is cut, so a cut never leaves part of one. The file keeps the
first and the last queries when they don't all fit: the last ones are nearest a crash.
Design: docs/specs/2026-12-23-server-queries-design.md in temper-platform.
"""
import json
import os
import re
import time
import urllib.request
from typing import Callable, Dict, List, Sequence

from journeys.run import _redact

NAME = "server-queries.log"
SOURCE = "temper-judge"  # this module's connection, left out of what it writes
QUERY_MAX = 4_000  # characters of a query the file shows
FETCH_MAX = 2 * QUERY_MAX  # characters of a query read from the server: room to redact a secret across the cut
ERROR_MAX = 500
FILE_MAX = 64_000
NOTE_ROOM = 200  # kept free for the notes on what was left out
MESSAGE_BUDGET_S = 30  # seconds spent asking the server for error messages, in all
COLUMNS = ("query_id", "state", "error_type", "error_code", "source", "created", "query", "query_length")
SQL = ("SELECT query_id, state, error_type, error_code, source, created, "
       f"substr(query, 1, {FETCH_MAX}) AS query, length(query) AS query_length "
       "FROM system.runtime.queries ORDER BY created")
STARTING = "SERVER_STARTING_UP"  # the health check's probes while the server came up: no driver sent them
QUERY_ID = re.compile(r"[0-9a-z_]{1,64}")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # the cell's own server, or nothing
        return None


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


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
        with _OPENER.open(req, timeout=5) as r:
            info = json.loads(r.read(4 * 1024 * 1024))
        return str(((info.get("failureInfo") or {}).get("message")) or "")
    except Exception:  # noqa: BLE001 - best effort: the query and its error code still show
        return ""


def _cut(text: str, limit: int, total: int = 0) -> str:
    total = max(total or 0, len(text))
    return text if total <= limit else f"{text[:limit]} [{total - limit} more characters]"


def _block(r: dict, message: str) -> str:
    status = "  ".join(x for x in (str(r.get("state") or ""),
                                     " ".join(str(v) for v in (r.get("error_type"), r.get("error_code")) if v))
                       if x)
    lines = [f"{r.get('created') or ''}  {status}" + (f"  ({r['source']})" if r.get("source") else "")]
    query = _cut(str(r.get("query") or ""), QUERY_MAX, int(r.get("query_length") or 0))
    lines += ["  " + line for line in query.splitlines() or [""]]
    if message:
        lines.append("  error: " + _cut(message, ERROR_MAX).replace("\n", "\n  "))
    return "\n".join(lines) + "\n"


def render(rows: List[dict], message_for: Callable[[dict], str], starting: int = 0) -> str:
    """The queries as text, oldest first, within FILE_MAX. When they don't all fit, the first and the last
    ones, with a line for those in between. ``message_for`` is asked only for the queries shown.
    ``starting``: how many readiness checks from before the server was up were left out."""
    left_out = f" ({starting} readiness check{'' if starting == 1 else 's'} from before it was up left out)" \
        if starting else ""
    head = f"What the server received: {len(rows)} quer{'y' if len(rows) == 1 else 'ies'}, oldest first{left_out}.\n"
    room = FILE_MAX - len(head) - 1 - NOTE_ROOM
    front: List[str] = []
    used, i = 0, 0
    while i < len(rows):
        b = _block(rows[i], message_for(rows[i]))
        if used + len(b) + 1 > room // 2:
            break
        front.append(b)
        used, i = used + len(b) + 1, i + 1
    back: List[str] = []
    j = len(rows) - 1
    while j >= i:
        b = _block(rows[j], message_for(rows[j]))
        if used + len(b) + 1 > room:
            break
        back.append(b)
        used, j = used + len(b) + 1, j - 1
    gap = [f"[{j - i + 1} queries in between not shown: the 64 KB limit]\n"] if j >= i else []
    return head + "\n" + "\n".join(front + gap + back[::-1])


def save(cp: dict, out: str, secrets: Sequence[str]) -> None:
    """Write server-queries.log to the evidence folder. Never raises."""
    secrets = [s for s in secrets if s]
    try:
        conn = _connect(cp)
        try:
            cur = conn.cursor()
            cur.execute(SQL)
            rows = [dict(zip(COLUMNS, row)) for row in cur.fetchall()]
        finally:
            conn.close()
        rows = [_redact(r, secrets) for r in rows if r.get("source") != SOURCE]
        kept = [r for r in rows if r.get("error_code") != STARTING]
        deadline, messages, unasked = time.monotonic() + MESSAGE_BUDGET_S, {}, set()

        def message_for(r: dict) -> str:
            qid = r.get("query_id") or ""
            if r.get("state") != "FAILED" or qid in unasked:
                return ""
            if qid not in messages:
                if time.monotonic() > deadline:
                    unasked.add(qid)
                    return ""
                messages[qid] = _redact(_failure_message(cp, qid), secrets)
            return messages[qid]

        text = render(kept, message_for, starting=len(rows) - len(kept))
        if unasked:
            text += (f"\n[error messages not fetched for {len(unasked)} failed quer"
                     f"{'y' if len(unasked) == 1 else 'ies'}: the {MESSAGE_BUDGET_S} s limit]\n")
    except Exception as e:  # noqa: BLE001 - evidence, never the cell's outcome
        text = _redact(f"Couldn't read the server's query history: {type(e).__name__}: {e}", secrets)[:500] + "\n"
    try:
        with open(os.path.join(out, NAME), "w", encoding="utf-8", errors="replace") as fh:
            fh.write(text)
    except Exception:  # noqa: BLE001 - a file it can't write is no evidence, not the cell's crash
        pass
