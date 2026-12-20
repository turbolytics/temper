"""A Snowflake or Trino client for the driver parity matrices: Python, ADBC or ODBC over DB-API.

    client.py --driver connector|adbc|odbc|trino|adbc-trino|odbc-starburst <actions.json> <results.json>
    client.py --driver connector --version

Trino drivers (the Starburst drivers matrix) connect with TRINO_HOST, TRINO_PORT, TRINO_USER,
TRINO_CATALOG and TRINO_SCHEMA, over plain HTTP with no password, as the runner sets them.

It does what a user's code does with the driver and nothing more. The protocol is in
docs/superpowers/plans/2026-12-12-snowflake-driver-parity.md. Credentials come from the
environment (SNOWFLAKE_ACCOUNT, SNOWFLAKE_USER, SNOWFLAKE_PASSWORD, SNOWFLAKE_ROLE,
SNOWFLAKE_WAREHOUSE, SNOWFLAKE_DATABASE) and are never written anywhere.
"""
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from importlib import metadata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from render import render, server_text, type_name  # noqa: E402

PACKAGES = {"connector": "snowflake-connector-python", "adbc": "adbc-driver-snowflake", "odbc": "pyodbc",
            "trino": "trino"}
TRINO_DRIVERS = ("trino", "adbc-trino", "odbc-starburst")


def driver_version(driver):
    """<package> <version>. The ODBC column is the Snowflake ODBC driver, not pyodbc: its version is the
    installed package's (dpkg), or SNOWFLAKE_ODBC_VERSION where it isn't installed from a .deb."""
    if driver == "adbc-trino":  # installed by dbc, not pip: the image records the version it installed
        return f"adbc-driver-trino {os.environ.get('TRINO_ADBC_VERSION', 'unknown')}"
    if driver == "odbc-starburst":
        import subprocess
        v = os.environ.get("STARBURST_ODBC_VERSION") or subprocess.run(
            ["dpkg-query", "-W", "-f=${Version}", "starburst-odbc"], capture_output=True, text=True).stdout.strip()
        return f"starburst-odbc {v or 'unknown'}"
    if driver == "odbc":
        import subprocess
        v = os.environ.get("SNOWFLAKE_ODBC_VERSION") or subprocess.run(
            ["dpkg-query", "-W", "-f=${Version}", "snowflake-odbc"], capture_output=True, text=True).stdout.strip()
        return f"snowflake-odbc {v or 'unknown'}"
    return f"{PACKAGES[driver]} {metadata.version(PACKAGES[driver])}"


def env(name):
    return os.environ.get(name, "")


def connect(driver, raw=False, transaction=False):
    """raw: values as the server sent them (the reference build's server-side text). Only the Trino Python
    client has that mode; every other driver ignores it. transaction: a connection without autocommit, so
    what follows runs inside a transaction (begin)."""
    if driver in TRINO_DRIVERS:
        return connect_trino(driver, raw, transaction)
    if driver == "connector":
        import snowflake.connector
        snowflake.connector.paramstyle = "qmark"
        return snowflake.connector.connect(account=env("SNOWFLAKE_ACCOUNT"), user=env("SNOWFLAKE_USER"),
                                           password=env("SNOWFLAKE_PASSWORD"), role=env("SNOWFLAKE_ROLE"),
                                           warehouse=env("SNOWFLAKE_WAREHOUSE"), database=env("SNOWFLAKE_DATABASE"),
                                           schema="PUBLIC", login_timeout=60)
    if driver == "adbc":
        import adbc_driver_snowflake.dbapi
        return adbc_driver_snowflake.dbapi.connect(db_kwargs={
            "adbc.snowflake.sql.account": env("SNOWFLAKE_ACCOUNT"), "username": env("SNOWFLAKE_USER"),
            "password": env("SNOWFLAKE_PASSWORD"), "adbc.snowflake.sql.role": env("SNOWFLAKE_ROLE"),
            "adbc.snowflake.sql.warehouse": env("SNOWFLAKE_WAREHOUSE"),
            "adbc.snowflake.sql.db": env("SNOWFLAKE_DATABASE"), "adbc.snowflake.sql.schema": "PUBLIC"},
            autocommit=True)
    if driver == "odbc":
        import pyodbc
        return pyodbc.connect(
            f"Driver={{{os.environ.get('SNOWFLAKE_ODBC_DRIVER', 'SnowflakeDSIIDriver')}}};"
            f"Server={env('SNOWFLAKE_ACCOUNT')}.snowflakecomputing.com;UID={env('SNOWFLAKE_USER')};"
            f"PWD={env('SNOWFLAKE_PASSWORD')};Role={env('SNOWFLAKE_ROLE')};Warehouse={env('SNOWFLAKE_WAREHOUSE')};"
            f"Database={env('SNOWFLAKE_DATABASE')};Schema=PUBLIC", autocommit=True, timeout=60)
    raise ValueError(f"unknown driver {driver!r}")


def connect_trino(driver, raw=False, transaction=False):
    host, port, user = env("TRINO_HOST"), int(env("TRINO_PORT") or 8080), env("TRINO_USER")
    catalog, schema = env("TRINO_CATALOG"), env("TRINO_SCHEMA")
    if driver == "trino":
        import trino.dbapi
        from trino.transaction import IsolationLevel
        return trino.dbapi.connect(host=host, port=port, user=user, catalog=catalog, schema=schema,
                                   http_scheme="http", legacy_primitive_types=raw,
                                   isolation_level=IsolationLevel.READ_COMMITTED if transaction
                                   else IsolationLevel.AUTOCOMMIT)
    if driver == "adbc-trino":
        from adbc_driver_manager import dbapi
        return dbapi.connect(driver="trino", db_kwargs={
            "uri": f"trino://{user}@{host}:{port}/{catalog}/{schema}?SSL=false"}, autocommit=not transaction)
    import pyodbc  # odbc-starburst: Starburst's driver refuses a connection with autocommit off
    # STARBURST_ODBC_OPTIONS: extra driver options, for checking a setting by hand. Empty in the matrix,
    # which runs the driver's defaults.
    extra = os.environ.get("STARBURST_ODBC_OPTIONS", "").strip().strip(";")
    return pyodbc.connect(
        f"Driver={{{os.environ.get('STARBURST_ODBC_DRIVER', 'Starburst ODBC Driver 64-bit')}}};"
        f"Server={host};Port={port};AuthenticationType=None;UID={user};SSL=0;"
        f"Catalog={catalog};Schema={schema}" + (f";{extra}" if extra else ""), autocommit=True, timeout=60)


def error_of(e):
    """Snowflake's error code, SQLSTATE and message, as each driver exposes them."""
    code = getattr(e, "errno", None) or getattr(e, "vendor_code", None) or getattr(e, "error_code", None)
    sqlstate = getattr(e, "sqlstate", None)
    msg = str(e)
    if code is None and getattr(e, "args", None):  # pyodbc: args = (sqlstate, "[Snowflake]... (1003) ...")
        if len(e.args) >= 2 and isinstance(e.args[0], str):
            sqlstate = sqlstate or e.args[0]
            m = re.search(r"\((\d{3,6})\)", str(e.args[1]))
            code = m.group(1) if m else None
    if code is None:
        m = re.search(r"\b(\d{6})\b", msg)
        code = m.group(1) if m else ""
    return {"code": str(code), "sqlstate": str(sqlstate or ""), "message": msg.splitlines()[0][:500] if msg else ""}


def run_sql(cur, sql, params):
    if params:
        cur.execute(sql, params)
    else:
        cur.execute(sql)


def _names():
    try:
        from snowflake.connector.constants import FIELD_ID_TO_NAME
        return FIELD_ID_TO_NAME
    except ImportError:
        return None


def fetch(cur, raw=False):
    """Columns, the driver's type names and the rows rendered. raw: the rows are the server's own text
    (server_text), read with the column types the server named."""
    desc = cur.description or []
    rows = cur.fetchall() if desc else []
    names = _names()
    if raw:
        return ([d[0] for d in desc], [str(d[1]) for d in desc],
                [[server_text(v, str(d[1])) for v, d in zip(row, desc)] for row in rows])
    return ([d[0] for d in desc], [type_name(d[1], names) for d in desc], [[render(v) for v in row] for row in rows])


def cancelled(e):
    text = str(e).lower()
    return "cancel" in text or getattr(e, "errno", None) == 604


def begin(driver, conn, raw=False):
    """Open a transaction through the driver's own API, never START TRANSACTION as SQL: the Trino and ADBC
    clients reconnect without autocommit, ODBC turns autocommit off. A driver's refusal is its result."""
    if driver in ("trino", "adbc-trino"):
        conn.close()
        return connect(driver, raw=raw, transaction=True)
    conn.autocommit = False
    return conn


def rollback(driver, conn, raw=False):
    """Roll back through the driver's own API, then go back to autocommit."""
    conn.rollback()
    if driver in ("trino", "adbc-trino"):
        conn.close()
        return connect(driver, raw=raw)
    conn.autocommit = True
    return conn


def _raw(driver, a) -> bool:
    """Whether this action reads the server's own text: the reference build asks (as_text), and only the
    Trino Python client can answer."""
    return bool(a.get("as_text")) and driver == "trino"


def do(driver, conn, a):
    r = {"id": a["id"], "status": "ok", "error": None}
    t0 = time.monotonic()
    try:
        if a["action"] == "connect":
            cur = conn.cursor()
            cur.execute("SELECT version()" if driver in TRINO_DRIVERS else "SELECT CURRENT_VERSION()")
            r["columns"], r["types"], r["rows"] = fetch(cur, raw=_raw(driver, a))
        elif a["action"] == "query":
            cur = conn.cursor()
            run_sql(cur, a["sql"], a.get("params"))
            r["columns"], r["types"], r["rows"] = fetch(cur, raw=_raw(driver, a))
        elif a["action"] == "execute":
            cur = conn.cursor()
            run_sql(cur, a["sql"], a.get("params"))
            r["rowcount"] = cur.rowcount if cur.rowcount is not None and cur.rowcount >= 0 else None
        elif a["action"] == "cancel" and driver == "connector":
            # The connector's documented cancel: submit asynchronously, abort by query ID, read the status.
            cur = conn.cursor()
            cur.execute_async(a["sql"], a.get("params")) if a.get("params") else cur.execute_async(a["sql"])
            qid = cur.sfqid
            time.sleep(float(a.get("cancel_after_s") or 2))
            cur.abort_query(qid)
            deadline = time.monotonic() + 60
            status = conn.get_query_status(qid)
            while conn.is_still_running(status) and time.monotonic() < deadline:
                time.sleep(0.5)
                status = conn.get_query_status(qid)
            name = getattr(status, "name", str(status))
            if name in ("ABORTED", "ABORTING") or "cancel" in name.lower():
                r["status"] = "cancelled"
            elif name == "SUCCESS":
                r["status"] = "ok"
            else:  # an aborted query reads as FAILED_WITH_ERROR: its error says whether it was the cancel
                try:
                    conn.get_query_status_throw_if_error(qid)
                    r["status"], r["error"] = "error", {"code": "", "sqlstate": "", "message": f"query status {name}"}
                except Exception as e:
                    if cancelled(e):
                        r["status"] = "cancelled"
                    else:
                        r["status"], r["error"] = "error", error_of(e)
            after = conn.cursor()
            after.execute("SELECT 1")
            r["after"] = fetch(after)[2]
        elif a["action"] == "cancel":
            cur, box = conn.cursor(), {}

            def work():
                try:
                    run_sql(cur, a["sql"], a.get("params"))
                    cur.fetchall()
                    box["done"] = True
                except Exception as e:  # the cancel surfaces here
                    box["error"] = e

            th = threading.Thread(target=work)
            th.start()
            time.sleep(float(a.get("cancel_after_s") or 2))
            if hasattr(cur, "adbc_cancel"):
                cur.adbc_cancel()
            elif hasattr(cur, "cancel"):
                cur.cancel()
            else:
                conn.cursor().execute(f"SELECT SYSTEM$CANCEL_QUERY('{cur.sfqid}')")
            th.join(timeout=60)
            if "error" in box:
                r["status"] = "cancelled" if cancelled(box["error"]) else "error"
                if r["status"] == "error":
                    r["error"] = error_of(box["error"])
            elif box.get("done"):
                r["status"] = "ok"  # the query finished before the cancel took effect
            else:
                r["status"], r["error"] = "error", {"code": "", "sqlstate": "", "message": "still running after cancel"}
            after = conn.cursor()
            after.execute("SELECT 1")
            r["after"] = fetch(after)[2]
        elif a["action"] == "concurrent":
            def one(_):
                c = connect(driver)
                try:
                    cur = c.cursor()
                    run_sql(cur, a["sql"], a.get("params"))
                    return fetch(cur)[2]
                finally:
                    c.close()

            n = int(a.get("n") or 1)
            with ThreadPoolExecutor(max_workers=n) as pool:
                outcomes = list(pool.map(lambda i: _try(one, i), range(n)))
            ok = [o for o in outcomes if not isinstance(o, Exception)]
            r["succeeded"] = len(ok)
            r["distinct"] = len({json.dumps(o) for o in ok})
            r["rows"] = ok[0] if ok else []
            if not ok:
                r["status"], r["error"] = "error", error_of(outcomes[0])
        else:
            raise ValueError(f"unknown action {a['action']!r}")
    except Exception as e:
        r["status"], r["error"] = "error", error_of(e)
    r["elapsed_ms"] = int((time.monotonic() - t0) * 1000)
    return r


def _try(fn, arg):
    try:
        return fn(arg)
    except Exception as e:
        return e


def write_results(path, version, results):
    """The results file, replaced whole: a temp file in the same folder, then a rename, so a reader never sees
    half a file and a crash leaves the results written so far. 0644: the worker reads it as another user."""
    tmp = os.path.join(os.path.dirname(os.path.abspath(path)), f".out-{os.getpid()}.json")
    with open(tmp, "w") as fh:
        json.dump({"driver": version, "results": results}, fh)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def main(argv):
    driver = argv[argv.index("--driver") + 1]
    rest = [a for i, a in enumerate(argv) if a != "--driver" and (i == 0 or argv[i - 1] != "--driver")]
    version = driver_version(driver)
    if "--version" in rest:
        print(version)
        return 0
    actions_path, results_path = rest[0], rest[1]
    with open(actions_path) as fh:
        actions = json.load(fh)["actions"]
    results, conn = [], None
    raw = any(_raw(driver, x) for x in actions)
    for a in actions:
        if conn is None and a["action"] != "concurrent":
            try:
                conn = connect(driver, raw=raw)
            except Exception as e:
                results.append({"id": a["id"], "status": "error", "error": error_of(e), "elapsed_ms": 0})
                write_results(results_path, version, results)
                continue
        if a["action"] in ("begin", "rollback"):
            r, t0 = {"id": a["id"], "status": "ok", "error": None}, time.monotonic()
            try:
                conn = (begin if a["action"] == "begin" else rollback)(driver, conn, raw=raw)
            except Exception as e:  # noqa: BLE001 - the driver's own refusal is the step's result
                r["status"], r["error"] = "error", error_of(e)
            r["elapsed_ms"] = int((time.monotonic() - t0) * 1000)
            results.append(r)
            write_results(results_path, version, results)
            continue
        results.append(do(driver, conn, a))
        write_results(results_path, version, results)  # as each action finishes: a crash keeps the steps before it
    if conn is not None:
        conn.close()
    write_results(results_path, version, results)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
