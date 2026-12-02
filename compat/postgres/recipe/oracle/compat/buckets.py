"""Group every scored difference into a bucket with a type, an impact tier
and a deterministic score.

A bucket is the set of ledger lines that share a type and a signature, and,
for crashes and silent wrong answers, whose signatures don't name a cause, a
feature (docs/superpowers/specs/2026-11-29-compat-buckets-design.md).
Score = severity x impact. Nothing here runs SQL or reads a database.
"""
import hashlib
import json
import re

import pglast

from compat.replay import REFUSED

SEVERITY = {"crash": 5, "silent": 4, "wrong_error": 3, "type": 2, "refused": 1}
BUCKETED = ("crash", "differs", "refused", "documented")
FLOOR = 0.01
# A line whose features all pass elsewhere takes its most specific one.
SPECIFIC = ("sql.function", "sql.type", "sql.operator", "sql.syntax", "sql.command")
TYPE_REASON = "different column types, same values"
# Types whose signature names the cause group across features; a crash's
# message ("server closed the connection") and "rows differ" don't, so those
# group by feature.
BY_FEATURE = ("crash", "silent")


def kind(line: dict) -> str | None:
    """The bucket type of a ledger line, or None for an outcome that isn't bucketed."""
    o = line.get("outcome")
    if o not in BUCKETED:
        return None
    if o == "crash":
        return "crash"
    if o == "refused":
        return "refused"
    a, b = line.get("a") or {}, line.get("b") or {}
    if o == "documented" and (b.get("sqlstate") == "0A000" or REFUSED.search(b.get("error") or "")):
        return "refused"
    if TYPE_REASON in (line.get("reason") or ""):
        return "type"
    if a.get("sqlstate") or b.get("sqlstate"):
        return "wrong_error"
    return "silent"


def normalize(message: str | None) -> str:
    """An error message with names, strings and numbers replaced by placeholders."""
    m = message or ""
    m = re.sub(r'"[^"]*"', '"<name>"', m)
    m = re.sub(r"'[^']*'", "'<s>'", m)
    m = re.sub(r"\d+", "<n>", m)
    return " ".join(m.split())


def answer(r: dict | None) -> str:
    """One side's answer as text: its rows, or its error."""
    if not r:
        return "(none)"
    if r.get("sqlstate"):
        return f"ERROR {r['sqlstate']}: {r.get('error') or ''}"
    return json.dumps(r.get("rows"))


def _types(side: dict) -> str:
    return ", ".join(str(t) for _, t in side.get("cols") or [])


def signature(line: dict, k: str) -> str:
    a, b = line.get("a") or {}, line.get("b") or {}
    if k in ("wrong_error", "refused", "crash"):
        return f"{a.get('sqlstate')} / {b.get('sqlstate')}: {normalize(b.get('error'))}"
    if k == "type":
        # Only the columns whose types differ: one cause, whatever sits beside it.
        pairs = [(str(x), str(y)) for (_, x), (_, y) in zip(a.get("cols") or [], b.get("cols") or []) if x != y]
        if pairs and len(a.get("cols") or []) == len(b.get("cols") or []):
            return ", ".join(f"{x} -> {y}" for x, y in dict.fromkeys(pairs))  # each pair once, in order
        return f"{_types(a)} -> {_types(b)}"
    if a.get("nrows") != b.get("nrows"):
        return "row count differs"
    for ra, rb in zip(a.get("rows") or [], b.get("rows") or []):
        if any((x is None) != (y is None) for x, y in zip(ra, rb)):
            return "NULL on one side"
    return "rows differ"


CATALOG_SCHEMAS = ("pg_catalog", "information_schema")


def _is_catalog(name: str) -> bool:
    schema, _, rel = name.rpartition(".")
    return schema in CATALOG_SCHEMAS or rel.startswith("pg_")


def shape(line: dict) -> str:
    """The statement's type ("select", "delete", ...), with "/catalog" when
    every relation it reads is a system catalog; "unparsed" when it doesn't
    parse. Crashes and silent wrong answers group by it, so a catalog query
    and a statement that changes data never share a bucket."""
    try:
        stmt = pglast.parse_sql(line.get("sql") or "")[0].stmt
    except Exception:
        return "unparsed"
    name = type(stmt).__name__
    out = (name[:-4] if name.endswith("Stmt") else name).lower()
    reads = [r for r in line.get("reads") or () if ":" not in r]
    if reads and all(_is_catalog(r) for r in reads):
        out += "/catalog"
    return out


def _specificity(ref: str):
    group = ref.split("/", 1)[0]
    return (SPECIFIC.index(group) if group in SPECIFIC else len(SPECIFIC), ref)


def feature(line: dict, passed: set) -> str:
    """The one unproven feature; "a|b|c" when blame is undecided; else, when
    every feature passes elsewhere, the most specific one."""
    refs = sorted(set(line.get("refs") or ()))
    unproven = [r for r in refs if r not in passed]
    if len(unproven) == 1:
        return unproven[0]
    if unproven:
        return "|".join(unproven)
    if refs:
        return min(refs, key=_specificity)
    return "unattributed"


def scored(feat: str, failed: set) -> bool:
    """Whether the score sees the bucket: any part of its feature fails."""
    return any(part in failed for part in feat.split("|"))


def impact(members: list, feat: str, weights: dict) -> int:
    if any(str(m.get("file", "")).startswith("app:") for m in members):
        return 10
    w = max(weights.get(part, FLOOR) for part in feat.split("|"))
    if w >= 0.1:
        return 10
    if w > FLOOR:
        return 5
    return 1


def _setup(m: dict) -> float:
    iso = m.get("isolated")
    return iso["setup"] if isinstance(iso, dict) and "setup" in iso else float("inf")


def _answers(rep: dict, k: str) -> dict:
    a, b = rep.get("a") or {}, rep.get("b") or {}
    if k == "type":  # the rows match; the types are the difference
        return {"postgres": f"{answer(a)} ({_types(a)})", "product": f"{answer(b)} ({_types(b)})"}
    return {"postgres": answer(a), "product": answer(b)}


def build(lines: list, passed: set, failed: set, weights: dict) -> list:
    """Every bucketed line in exactly one bucket, ranked."""
    groups = {}
    for pos, line in enumerate(lines):  # pos: the line's place in the ledger
        k = kind(line)
        if not k:
            continue
        feat = feature(line, passed)
        sig = signature(line, k)
        documented = line.get("outcome") == "documented"
        # A line the isolated check couldn't verify never shares a bucket with a root.
        unverified = (line.get("isolated") or {}).get("result") == "unverified"
        shp = shape(line) if k in BY_FEATURE else ""
        key = (k, documented, feat if k in BY_FEATURE else "", shp, sig, unverified)
        groups.setdefault(key, []).append((feat, line, pos))
    out = []
    for (k, documented, _, shp, sig, unverified), pairs in groups.items():
        # Input order must not matter: members sort by location.
        pairs = sorted(pairs, key=lambda p: (str(p[1].get("file")), p[1].get("line") or 0, p[1].get("sql") or "", p[2]))
        members = [m for _, m, _ in pairs]
        positions = [n for _, _, n in pairs]
        counts = {}
        for f, _, _ in pairs:
            counts[f] = counts.get(f, 0) + 1
        features = sorted(counts)
        feat = min(features, key=lambda f: (-counts[f], f))  # the one most statements blame
        r = min(range(len(members)),
                key=lambda i: (_setup(members[i]), str(members[i].get("file")), members[i].get("line") or 0))
        rep = members[r]
        imp = max(impact(members, f, weights) for f in features)
        out.append({
            "score": SEVERITY[k] * imp, "severity": SEVERITY[k], "impact": imp, "type": k,
            "documented": documented, "feature": feat, "features": features,
            "scored": any(scored(f, failed) for f in features), "signature": sig,
            "unverified": unverified, "members": len(members),
            **({"shape": shp} if k in BY_FEATURE else {}),
            "app_members": sum(1 for m in members if str(m.get("file", "")).startswith("app:")),
            "representative": {"file": rep.get("file"), "line": rep.get("line"), "sql": rep.get("sql"),
                               "n": positions[r], **_answers(rep, k)},
            "positions": positions,
            "locations": [f"{m.get('file')}:{m.get('line')}" for m in members],
            # A bucket without unverified lines keeps the id it had before they grouped apart.
            "_key": "\x1f".join([k, str(documented), feat if k in BY_FEATURE else ""]
                                 + ([shp] if k in BY_FEATURE else []) + [sig])
                    + ("\x1funverified" if unverified else ""),
        })
    out.sort(key=lambda b: (-b["score"], -b["app_members"], -b["members"], b["_key"]))
    for rank, b in enumerate(out, 1):
        b["rank"] = rank
        # A stable name for the bucket that a review file can point at.
        b["id"] = hashlib.sha256(b.pop("_key").encode()).hexdigest()[:10]
    return out
