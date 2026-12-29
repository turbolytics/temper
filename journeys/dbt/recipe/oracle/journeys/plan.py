"""`oracle plan` — the cells a report needs, read from its manifest.

    oracle plan --report dbt-postgres --root /journeys            # journey subject reference k, one per line
    oracle plan --report dbt-postgres --root /journeys --services # the Compose services to bring up

The runner script reads this, so the cells, the answer key and the repeat count
always come from the committed manifest and subject files, never from a script.
"""
import argparse
import os

from journeys.reports import load_report
from journeys.subjects import load_subject

K = 5
K_CREDENTIALED = 2  # each run on a hosted, credentialed service costs money


def _report(root, report_id):
    report = load_report(os.path.join(root, "reports", report_id + ".yml"))
    subjects = {sid: load_subject(os.path.join(root, "subjects", sid + ".yml")) for sid in report.subjects}
    journeys = report.journeys or sorted(
        f[:-4] for f in os.listdir(os.path.join(root, "journeys")) if f.endswith(".yml"))
    return report, subjects, journeys


def cells(root: str, report_id: str):
    report, subjects, journeys = _report(root, report_id)
    out = []
    for j in journeys:
        for sid in report.subjects:
            k = K_CREDENTIALED if subjects[sid].connect.get("secret_env") else K
            out.append((j, sid, report.answer_key or sid, k))
    return out


def services(root: str, report_id: str):
    report, subjects, _ = _report(root, report_id)
    wanted = list(report.subjects) + ([report.answer_key] if report.answer_key else [])
    out = []
    for sid in wanted:
        subj = subjects.get(sid) or load_subject(os.path.join(root, "subjects", sid + ".yml"))
        svc = subj.connect.get("service") if subj.connect.get("via") == "compose" else None
        if svc and svc not in out:
            out.append(svc)
    return out


def secret_envs(root: str, report_id: str):
    """The environment variables a report's subjects read their login from (the credential,
    and any host, user, role, warehouse, database or path), by name only."""
    report, subjects, _ = _report(root, report_id)
    out = []
    for sid in report.subjects:
        for key in ("secret_env", "host_env", "user_env", "role_env", "warehouse_env", "dbname_env", "path_env"):
            name = subjects[sid].connect.get(key)
            if name and name not in out:
                out.append(name)
    return out


def main(argv) -> int:
    ap = argparse.ArgumentParser(prog="oracle plan")
    ap.add_argument("--report", required=True)
    ap.add_argument("--root", default=os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
    ap.add_argument("--services", action="store_true")
    ap.add_argument("--secret-env", action="store_true")
    a = ap.parse_args(argv)
    if a.services:
        print(" ".join(services(a.root, a.report)))
    elif a.secret_env:
        print(" ".join(secret_envs(a.root, a.report)))
    else:
        for j, s, ref, k in cells(a.root, a.report):
            print(j, s, ref, k)
    return 0
