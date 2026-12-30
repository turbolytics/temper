"""The real RunnerIO seam: dbt and table fetch, run inside the runner container.

The pure helpers are unit-tested. ``LocalRunnerIO`` is the live seam that
``run.run_cell`` drives; it is exercised by live runs. A subject is reached by
its Compose service name, or by the host, path and credentials its subject file
names. A subject reads any credential from the environment variable its
``secret_env`` names; no credential is ever written to a profile, log or ledger.
"""
import os
import re
import subprocess
import uuid
from typing import List, Optional

from journeys.compare import Table

# Lines that mean a backend died or a connection was dropped under the user.
CRASH_MARKERS = [
    re.compile(r"server closed the connection unexpectedly"),
    re.compile(r"terminated by signal 11"),
    re.compile(r"Segmentation fault"),
    re.compile(r"SIGSEGV"),
    re.compile(r"terminating connection due to"),
]


def count_crashes(log_text: str) -> int:
    """How many dropped-backend / segfault signals the log carries."""
    return sum(
        1 for line in log_text.splitlines() if any(m.search(line) for m in CRASH_MARKERS)
    )


def parse_package_lock(text: str) -> List[str]:
    """The package versions dbt deps resolved, from package-lock.yml: one line each,
    "owner/name version" or "git-url @ revision"."""
    import yaml

    try:
        doc = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return []
    out = []
    for p in doc.get("packages") or []:
        if p.get("package"):
            out.append(f"{p['package']} {p.get('version', '')}".strip())
        elif p.get("git"):
            out.append(f"{p['git']} @ {p.get('revision', '')}".strip())
        elif p.get("local"):
            out.append(f"local {p['local']}")
    return out


def crash_signal_definition() -> str:
    """What the page calls a crash signal, generated from the markers counted above."""
    markers = ", ".join(f"“{m.pattern}”" for m in CRASH_MARKERS)
    return ("Crash signals are lines in dbt's output that say the database dropped the "
            f"connection or a backend process died. The lines counted contain: {markers}.")


_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_DBT_ERROR = re.compile(r"\b(Database|Runtime|Compilation) Error in ")
# dbt v2 prints each error on one line: "[error] [SerializationError (dbt1013)]: message"
_DBT2_ERROR = re.compile(r"^\[error\] \[[^\]]*\]: (.+)$")


# The databases this runner creates: j_<8 hex> for a run, ref_<8 hex> for a
# reference build (see fresh() and build_reference()). An error that names one
# names "this run's database", so one error reads the same in every run.
RUN_DATABASE = re.compile(r"\b(?:j|ref)_[0-9a-f]{8}\b")

# A seed table as dbt v1 ("OK loaded seed file public.raw_orders") and dbt v2
# ("Succeeded seed  public.raw_orders (table)") report it.
_SEEDED = re.compile(r"(?:OK loaded seed file|Succeeded seed)\s+([\w$]+\.[\w$]+)")


# What failed inside a step: dbt v2 prints "Failed [  1.23s] hook  <name>",
# dbt v1 "ERROR creating sql view model public.stg_orders".
_FAILED_V2 = re.compile(r"^\s*Failed \[[^\]]*\]\s+(\w+)\s+(\S+)")
_FAILED_V1 = re.compile(r"ERROR creating .*?\b(model|seed|snapshot) ([\w$]+\.[\w$]+)")


def failed_nodes(log_text: str) -> List[str]:
    """The nodes a dbt log says failed ("hook elementary-on-run-end-0",
    "model public.stg_orders"), in order of first appearance."""
    out = []
    for line in _ANSI.sub("", log_text).splitlines():
        m = _FAILED_V2.match(line) or _FAILED_V1.search(line)
        if m and f"{m.group(1)} {m.group(2)}" not in out:
            out.append(f"{m.group(1)} {m.group(2)}")
    return out


def seeded_tables(log_text: str) -> List[str]:
    """The schema.table names a `dbt seed` log says it loaded, sorted."""
    return sorted({m.group(1) for m in _SEEDED.finditer(_ANSI.sub("", log_text))})


def stop_errors(log_text: str) -> List[str]:
    """The distinct error messages dbt printed, in order of first appearance.

    dbt prints the message on the line after "<Kind> Error in model ...". Only
    the first sentence is kept (detail such as catalog version numbers varies
    run to run), and a bracketed line, which wraps a message already printed
    plainly, is skipped.
    """
    lines = [_ANSI.sub("", line) for line in log_text.splitlines()]
    out = []
    for i, line in enumerate(lines):
        v2 = _DBT2_ERROR.match(line.strip())
        if v2:
            msg = v2.group(1).strip()
        elif _DBT_ERROR.search(line) and i + 1 < len(lines):
            msg = lines[i + 1].strip()
            if not msg or msg.startswith("["):
                continue
        else:
            continue
        msg = RUN_DATABASE.sub("<this run's database>", msg.split(". ", 1)[0].rstrip("."))
        if msg not in out:
            out.append(msg)
    return out


def output_tail(out: str, n: int = 40) -> List[str]:
    """A failing step's last non-empty lines, each cut to 300 characters: what a part that expects a
    particular error is matched against."""
    return [ln.strip()[:300] for ln in out.splitlines() if ln.strip()][-n:]


def run_with_timeout(cmd: List[str], timeout: float, cwd: str = None, env=None):
    """(exit code, output, timed out). A step that hangs is killed, never waited on
    forever, and its partial output is kept as evidence."""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=cwd, env=env)
    try:
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode, out or "", False
    except subprocess.TimeoutExpired:
        proc.kill()
        out, _ = proc.communicate()
        return -9, out or "", True


# dbt v2 downloads its database drivers (ADBC) on first use, into its cache. A
# run's network has no route to the internet, so the image downloads them at
# build time, for the dbt v2 it pins (see the runner Dockerfile). dbt v2 must
# see them read-only: it uses a cached driver it can't replace, but tries to
# refresh one it can, and that fails with no internet.
DBT2_DRIVERS = "/opt/dbt2-drivers"


def drivers_for(dbt_bin: str) -> str:
    """The read-only drivers a dbt v2 binary downloaded when the image was built:
    /opt/<env>/bin/dbt keeps them in /opt/<env>-drivers. Each dbt v2 build
    downloads the driver versions it was released with."""
    return os.path.dirname(os.path.dirname(dbt_bin)) + "-drivers"


def dbt2_env(env, drivers: str = DBT2_DRIVERS):
    """dbt v2's environment: its cache is the image's read-only drivers, when the
    image has them."""
    if not os.path.isdir(drivers):
        return dict(env)
    return {**env, "XDG_CACHE_HOME": drivers}


def dbt_version(output: str) -> Optional[str]:
    """Which dbt a `dbt --version` printed: dbt v2 prints "dbt 2.0.18", dbt v1 a
    "Core:" block whose "installed:" line holds dbt-core's version."""
    for line in output.splitlines():
        line = re.sub(r"\x1b\[[0-9;]*m", "", line).strip()
        if re.fullmatch(r"dbt \d+\.\d+\.\S+", line):
            return line
        m = re.match(r"- installed:\s*(\S+)", line)
        if m:
            return "dbt-core " + m.group(1)
    return None


def dbt_cmd(cmd: List[str], profiles_dir: str, project_dir: str, dbt_bin: str = "dbt") -> List[str]:
    """A journey step's dbt command, run with the subject's dbt, with the profiles
    and project dirs pinned. The journey quotes the command as `dbt ...`; only the
    executable changes."""
    cmd = list(cmd)
    if not cmd or cmd[0] != "dbt":
        return cmd  # another tool (dbt-autofix): run as written, in the project directory
    cmd[0] = dbt_bin
    return cmd + ["--profiles-dir", profiles_dir, "--project-dir", project_dir]


def _conn(cp, dbname):
    import psycopg

    kw = dict(host=cp["host"], port=cp["port"], dbname=dbname, user=cp["user"], autocommit=True)
    if cp["password"]:
        kw["password"] = cp["password"]
    for opt in ("sslmode", "sslrootcert"):
        if cp.get(opt):
            kw[opt] = cp[opt]
    return psycopg.connect(**kw)


def _named(c, field, default=None):
    """A connection field: the value of the variable ``<field>_env`` names when it is set, else the
    literal ``<field>``. A named variable with no value is an error: falling back to the literal
    would run as another login."""
    name = c.get(f"{field}_env")
    if not name:
        return c.get(field, default)
    value = os.environ.get(name, "")
    if not value:
        raise ValueError(f"{field}_env names {name}, which has no value")
    return value


def _cp(subj):
    """A subject's PostgreSQL connection parameters, with local defaults.

    A Compose subject is reached by service name; a hosted one by ``host``. A
    credential comes from the environment variable ``secret_env`` names, and the
    user and database from ``user_env`` and ``dbname_env`` when they are set.
    """
    c = subj.connect
    secret_env = c.get("secret_env")
    return {
        # host_env: a host kept out of the repository (it may carry an account id)
        "host": (os.environ.get(c["host_env"], "") if c.get("host_env") else None)
        or c.get("host") or c.get("service", subj.id),
        "port": int(c.get("port", 5432)),
        "user": _named(c, "user", "postgres"),
        "user_env": c.get("user_env"),
        "password": os.environ.get(secret_env, "") if secret_env else c.get("password", "postgres"),
        "password_env": secret_env,
        "sslmode": c.get("sslmode"),
        "sslrootcert": c.get("sslrootcert"),
        "maintdb": _named(c, "dbname", "postgres"),  # the database to connect to
        "maintdb_env": c.get("dbname_env"),
        "shared": bool(c.get("shared")),         # one database for every run: a fresh schema each
    }


def _ch_cp(subj):
    """A ClickHouse subject's HTTP connection parameters, with local defaults.
    The password comes from the environment variable ``secret_env`` names."""
    c = subj.connect
    secret_env = c.get("secret_env")
    return {
        "host": (os.environ.get(c["host_env"], "") if c.get("host_env") else None)
        or c.get("host") or c.get("service", subj.id),
        "port": int(c.get("port", 8123)),
        "user": _named(c, "user", "default"),
        "user_env": c.get("user_env"),
        "password": os.environ.get(secret_env, "") if secret_env else c.get("password", ""),
        "password_env": secret_env,
        "secure": bool(c.get("secure")),  # TLS: a hosted service such as ClickHouse Cloud (HTTPS on 8443)
    }


def _sf_cp(subj):
    """A Snowflake subject's connection parameters. The account identifier and the
    token come from the environment variables ``host_env`` and ``secret_env`` name;
    user, role and warehouse from the subject's definition, or from the variables
    ``user_env``, ``role_env`` and ``warehouse_env`` name."""
    c = subj.connect
    account_env, secret_env = c.get("host_env"), c.get("secret_env")
    return {
        "account": os.environ.get(account_env, "") if account_env else c.get("account", ""),
        "account_env": account_env,
        "user": _named(c, "user", ""),
        "role": _named(c, "role", ""),
        "warehouse": _named(c, "warehouse", ""),
        **{f"{field}_env": c.get(f"{field}_env") for field in ("user", "role", "warehouse")},
        "password": os.environ.get(secret_env, "") if secret_env else c.get("password", ""),
        "password_env": secret_env,
    }


def _sf_conn(cp, database=None):
    import snowflake.connector

    kw = dict(account=cp["account"], user=cp["user"], password=cp["password"], role=cp["role"],
              warehouse=cp["warehouse"], login_timeout=60)
    if database:
        kw["database"] = database
    return snowflake.connector.connect(**kw)


def _ch_client(cp):
    import clickhouse_connect

    return clickhouse_connect.get_client(host=cp["host"], port=cp["port"], username=cp["user"],
                                         password=cp["password"], secure=bool(cp.get("secure")))


_CH_TYPES = [
    ("DateTime64", "timestamp"), ("DateTime", "timestamp"), ("Date32", "date"), ("Date", "date"),
    ("Decimal", "numeric"), ("Float64", "double precision"), ("Float32", "real"),
    ("Int128", "numeric"), ("Int256", "numeric"), ("UInt128", "numeric"), ("UInt256", "numeric"),
    ("Int64", "bigint"), ("UInt64", "bigint"), ("UInt32", "bigint"), ("Int32", "int"),
    ("Int16", "smallint"), ("UInt16", "int"), ("Int8", "smallint"), ("UInt8", "smallint"),
    ("FixedString", "text"), ("String", "text"), ("Bool", "boolean"), ("UUID", "uuid"),
]


def ch_columns(res, describe):
    """A ClickHouse result's column names and comparison types. An empty result carries
    no columns, so describe() (DESCRIBE TABLE's name and type rows) supplies them."""
    if res.column_names:
        columns = list(res.column_names)
        return columns, {col: ch_type(t.name) for col, t in zip(columns, res.column_types)}
    described = [(row[0], row[1]) for row in describe()]
    return [n for n, _ in described], {n: ch_type(t) for n, t in described}


def ch_type(t) -> str:
    """A ClickHouse column type, as the comparison names it. Nullable and
    LowCardinality wrap a type without changing its values, so they're removed."""
    t = str(t).strip()
    for wrapper in ("LowCardinality(", "Nullable("):
        while t.startswith(wrapper) and t.endswith(")"):
            t = t[len(wrapper):-1].strip()
    for prefix, name in _CH_TYPES:
        if t.startswith(prefix):
            if name == "timestamp" and "'" in t:  # DateTime('UTC'), DateTime64(6, 'UTC'): a time zone
                return "timestamptz"
            return name
    return t.lower()


_OID_TYPES = {
    16: "boolean", 20: "bigint", 21: "smallint", 23: "int", 25: "text", 700: "real",
    701: "double precision", 1043: "text", 1082: "date", 1114: "timestamp",
    1184: "timestamptz", 1700: "numeric",
}


_SF_TYPES = {
    "REAL": "double precision", "TEXT": "text", "DATE": "date", "TIMESTAMP": "timestamp",
    "TIMESTAMP_NTZ": "timestamp", "TIMESTAMP_LTZ": "timestamptz", "TIMESTAMP_TZ": "timestamptz",
    "BOOLEAN": "boolean", "TIME": "time",
}


def _sf_type_name(type_code) -> str:
    """snowflake-connector's name for a column's type code (FIXED, TEXT, ...)."""
    from snowflake.connector.constants import FIELD_ID_TO_NAME

    return FIELD_ID_TO_NAME.get(type_code, str(type_code))


def sf_type(type_name: str, scale) -> str:
    """A Snowflake column type, as the comparison names it. Every Snowflake number is
    NUMBER (FIXED): a scale of 0 holds whole numbers, any other scale decimals."""
    if type_name == "FIXED":
        return "bigint" if not scale else "numeric"
    return _SF_TYPES.get(type_name, type_name.lower())


_TRINO_TYPES = [
    ("timestamp", "timestamp"), ("decimal", "numeric"), ("double", "double precision"), ("real", "real"),
    ("bigint", "bigint"), ("integer", "int"), ("smallint", "smallint"), ("tinyint", "smallint"),
    ("varchar", "text"), ("char", "text"), ("date", "date"), ("boolean", "boolean"), ("uuid", "uuid"),
]


def trino_type(t) -> str:
    """A Trino column type, as the comparison names it."""
    t = str(t).strip().lower()
    if t.startswith("timestamp") and t.endswith("with time zone"):
        return "timestamptz"
    for prefix, name in _TRINO_TYPES:
        if t.startswith(prefix):
            return name
    return t


_SPARK_TYPES = {
    "int": "int", "integer": "int", "bigint": "bigint", "smallint": "smallint", "tinyint": "smallint",
    "double": "double precision", "float": "real", "string": "text", "date": "date", "boolean": "boolean",
    # Spark's TIMESTAMP is an instant shown in the session time zone; TIMESTAMP_NTZ has no zone.
    "timestamp": "timestamptz", "timestamp_ntz": "timestamp",
}


def spark_type(t) -> str:
    """A Spark column type, as the comparison names it."""
    t = str(t).strip().lower()
    if t.startswith("decimal"):
        return "numeric"
    if t.startswith(("varchar", "char")):
        return "text"
    return _SPARK_TYPES.get(t, t)


def trino_value(v, comparison_type: str) -> str:
    """A value read from Trino as text (legacy_primitive_types). A timestamp with a time
    zone prints as "... UTC"; the offset form is what the comparison parses."""
    s = str(v)
    if comparison_type == "timestamptz" and s.endswith(" UTC"):
        return s[:-4] + "+00:00"
    return s


def _trino_cp(subj):
    c = subj.connect
    return {"host": c.get("host") or c.get("service", subj.id), "port": int(c.get("port", 8080)),
            "user": _named(c, "user", "temper"), "user_env": c.get("user_env"), "catalog": c.get("catalog", "lake")}


def _trino_conn(cp):
    import trino

    # legacy_primitive_types: temporal and decimal values arrive as Trino prints them, so a
    # value Python can't hold (year 10000, which Trino's default timestamp(3) can round to)
    # is still read and shown, not lost as "could not read".
    return trino.dbapi.connect(host=cp["host"], port=cp["port"], user=cp["user"], catalog=cp["catalog"],
                               legacy_primitive_types=True)


def _spark_cp(subj):
    c = subj.connect
    return {"host": c.get("host") or c.get("service", subj.id), "port": int(c.get("port", 10000))}


def _spark_conn(cp):
    from pyhive import hive

    return hive.connect(host=cp["host"], port=cp["port"], auth="NONE")


def _oid_type(oid) -> str:
    return _OID_TYPES.get(oid, f"oid:{oid}")


_BUILT_KINDS = ("model.", "seed.", "snapshot.")


def built_relations(run_results: dict, manifest: dict = None) -> set:
    """schema.table for every model, seed and snapshot one dbt command built.

    Uses each result's relation_name; dbt 1.12 leaves it null for seeds, so the
    manifest's schema and alias fill it in.
    """
    nodes = (manifest or {}).get("nodes", {})
    out = set()
    for r in run_results.get("results", []):
        uid = r.get("unique_id", "")
        if not uid.startswith(_BUILT_KINDS) or r.get("status") != "success":
            continue
        parts = [p.strip('"`') for p in (r.get("relation_name") or "").split(".")]
        if len(parts) >= 2:
            out.add(".".join(parts[-2:]))
        elif uid in nodes:
            node = nodes[uid]
            out.add(f"{node['schema']}.{node.get('alias') or node['name']}")
    return out


def node_results(run_results: dict, manifest: dict, target_schema: str, fold_case: bool = False) -> dict:
    """Each node one dbt command ran (journeys.parts): models, seeds and snapshots by
    canonical name, tests as "test:<name>", each {"status", "message"}."""
    nodes = (manifest or {}).get("nodes", {})
    out = {}
    for r in run_results.get("results", []):
        uid = r.get("unique_id", "")
        entry = {"status": r.get("status"), "message": r.get("message")}
        if uid.startswith("test."):
            name = nodes.get(uid, {}).get("name") or uid.split(".")[2]
            out["test:" + name] = entry
            continue
        if uid.startswith("unit_test."):  # unit_test.<project>.<model>.<name>
            out["test:" + uid.split(".")[-1]] = entry
            continue
        if not uid.startswith(_BUILT_KINDS):
            continue
        parts = [p.strip('"`') for p in (r.get("relation_name") or "").split(".")]
        if len(parts) >= 2:
            rel = ".".join(parts[-2:])
        elif uid in nodes:
            rel = f"{nodes[uid]['schema']}.{nodes[uid].get('alias') or nodes[uid]['name']}"
        else:
            continue
        out[canonical_key(rel, target_schema, fold_case=fold_case)] = entry
    return out


def canonical_key(rel: str, target_schema: str, fold_case: bool = False) -> str:
    """Name a built model independent of its run's schema.

    A fresh run on a shared database (one database for every run) gets its own
    schema, j_ab12, so j_ab12.customers and j_ab12_elementary.t become public.customers
    and public_elementary.t, the names a fresh PostgreSQL database gives them.

    fold_case (Snowflake): dbt v1 names PUBLIC.CUSTOMERS where dbt v2 may name
    public.customers, so both become public.customers.
    """
    if fold_case:
        rel, target_schema = rel.lower(), target_schema.lower()
    schema, _, table = rel.partition(".")
    if schema == target_schema:
        schema = "public"
    elif schema.startswith(target_schema + "_"):
        schema = "public" + schema[len(target_schema):]
    return f"{schema}.{table}"


def profile_yaml(name: str, adapter: str, threads: int, **f) -> str:
    """profiles.yml for one target. A credential never appears here: a password
    is written as dbt's env_var() of the variable that holds it, and so is any
    other field given with its ``<field>_env``."""
    import yaml

    env = lambda name, value: "{{ env_var('%s') }}" % name if name else value  # noqa: E731
    field = lambda key: env(f.get(key + "_env"), f[key])  # noqa: E731
    if adapter == "dbt-duckdb":
        out = {"type": "duckdb", "path": field("path"), "schema": f["schema"], "threads": threads}
    elif adapter == "dbt-clickhouse":
        out = {"type": "clickhouse", "host": f["host"], "port": f["port"], "user": field("user"),
               "password": field("password"), "schema": f["schema"], "secure": bool(f.get("secure")),
               "threads": threads}
    elif adapter == "dbt-snowflake":
        out = {"type": "snowflake", "account": field("account"), "user": field("user"),
               "password": field("password"), "role": field("role"),
               "warehouse": field("warehouse"), "database": f["database"], "schema": f["schema"], "threads": threads}
    elif adapter == "dbt-trino":
        out = {"type": "trino", "method": "none", "host": f["host"], "port": f["port"], "http_scheme": "http",
               "user": field("user"), "database": f["catalog"], "schema": f["schema"], "threads": threads}
    elif adapter == "dbt-spark":
        out = {"type": "spark", "method": "thrift", "host": f["host"], "port": f["port"], "schema": f["schema"],
               "threads": threads}
    elif adapter == "dbt-redshift":
        out = {"type": "redshift", "host": f["host"], "port": f["port"], "user": field("user"),
               "password": field("password"), "dbname": field("dbname"), "schema": f["schema"], "threads": threads}
    else:
        out = {"type": "postgres", "host": f["host"], "port": f["port"], "user": field("user"),
               "password": field("password"), "dbname": field("dbname"), "schema": f["schema"], "threads": threads}
        for opt in ("sslmode", "sslrootcert"):
            if f.get(opt):
                out[opt] = f[opt]
    return yaml.safe_dump({name: {"target": "subject", "outputs": {"subject": out}}}, sort_keys=False)


_DUCK_TYPES = [
    ("TIMESTAMP WITH TIME ZONE", "timestamptz"), ("TIMESTAMPTZ", "timestamptz"),
    ("TIMESTAMP", "timestamp"), ("DECIMAL", "numeric"), ("NUMERIC", "numeric"),
    ("DOUBLE", "double precision"), ("FLOAT", "real"), ("REAL", "real"),
    ("HUGEINT", "bigint"), ("BIGINT", "bigint"), ("SMALLINT", "smallint"), ("TINYINT", "smallint"),
    ("INTEGER", "int"), ("VARCHAR", "text"), ("DATE", "date"), ("BOOLEAN", "boolean"),
]


def duck_type(t) -> str:
    """A DuckDB column type, as the comparison names it."""
    u = str(t).upper()
    for prefix, name in _DUCK_TYPES:
        if u.startswith(prefix):
            return name
    return u.lower()


class LocalRunnerIO:
    """Runs dbt as a subprocess and fetches tables, from inside the runner container.

    One instance per (subject, reference) cell. A PostgreSQL service gets a
    fresh database per run; a local DuckDB subject a fresh file. A shared
    database (``shared: true``, PostgreSQL or a DuckDB ``path``) gets a fresh
    schema per run, dropped when the run ends.
    """

    def __init__(self, subject, reference, project_dir, profiles_dir, log_dir, threads=4,
                 work_dir=None, secrets=None, step_timeout=1800):
        import tempfile

        self.secrets = list(secrets or [])
        self.step_timeout = step_timeout
        self.subject = subject
        self.reference = reference
        self.project_dir = project_dir
        self._src_project = project_dir  # never written to: each run copies it
        self.server_version = None
        self.dbt_version = None  # which dbt the subject ran, from its own --version
        self.profiles_dir = profiles_dir
        self.log_dir = log_dir
        self.threads = threads
        self.work_dir = work_dir or os.path.join(tempfile.gettempdir(), "journeys")
        self._db = None       # the current run's id: a database, a file or a schema
        self._ref_db = None   # the reference build's id
        self._built = {}      # canonical name -> actual schema.table, this run
        self._ref_built = {}  # canonical name -> actual schema.table, reference build
        self._ref_snapshot = None  # canonical name -> Table, a reference saved by `oracle reference`

    # -- where a run lives -------------------------------------------------
    def _loc(self, subj, run) -> dict:
        if subj.adapter == "dbt-duckdb":
            path = _named(subj.connect, "path")
            if path:
                return {"kind": "duck", "path": path, "path_env": subj.connect.get("path_env"), "schema": run,
                        "shared": subj.connect.get("shared", True)}
            # One directory per run with a fixed file name: DuckDB names the catalog after
            # the file, and a catalog named like the schema makes "run.table" ambiguous.
            return {"kind": "duck", "path": os.path.join(self.work_dir, run, "dbt.duckdb"), "schema": run,
                    "shared": False}
        if subj.adapter == "dbt-snowflake":
            # A database per run: unquoted names are upper case in Snowflake, so the run's is too.
            return {"kind": "sf", "cp": _sf_cp(subj), "database": run.upper(), "schema": "PUBLIC", "shared": False}
        if subj.adapter == "dbt-trino":  # a schema per run in the lake catalog, dropped after the run
            return {"kind": "trino", "cp": _trino_cp(subj), "schema": run, "shared": True}
        if subj.adapter == "dbt-spark":  # a schema (Spark database) per run, dropped after the run
            return {"kind": "spark", "cp": _spark_cp(subj), "schema": run, "shared": True}
        if subj.adapter == "dbt-clickhouse":
            # dbt-clickhouse's schema is a database: dbt creates j_<id> (and j_<id>_*) itself.
            return {"kind": "ch", "cp": _ch_cp(subj), "schema": run, "shared": True}
        cp = _cp(subj)
        if cp["shared"]:
            return {"kind": "pg", "cp": cp, "dbname": cp["maintdb"], "schema": run, "shared": True}
        return {"kind": "pg", "cp": cp, "dbname": run, "schema": "public", "shared": False}

    def _profile_name(self) -> str:
        # dbt resolves the profile named in the project's dbt_project.yml.
        import yaml

        with open(os.path.join(self.project_dir, "dbt_project.yml")) as fh:
            return yaml.safe_load(fh).get("profile", "default")

    def _start(self, subj, run) -> None:
        """Create the run's isolated place and point dbt at it."""
        loc = self._loc(subj, run)
        if loc["kind"] == "ch":
            cp = loc["cp"]
            text = profile_yaml(self._profile_name(), subj.adapter, self.threads, host=cp["host"], port=cp["port"],
                                user=cp["user"], user_env=cp["user_env"], password=cp["password"],
                                password_env=cp["password_env"], schema=loc["schema"], secure=cp["secure"])
        elif loc["kind"] == "trino":  # dbt creates the run's schema itself
            cp = loc["cp"]
            text = profile_yaml(self._profile_name(), subj.adapter, self.threads, host=cp["host"], port=cp["port"],
                                user=cp["user"], user_env=cp["user_env"], catalog=cp["catalog"],
                                schema=loc["schema"])
        elif loc["kind"] == "spark":
            cp = loc["cp"]
            text = profile_yaml(self._profile_name(), subj.adapter, self.threads, host=cp["host"], port=cp["port"],
                                schema=loc["schema"])
        elif loc["kind"] == "sf":
            cp = loc["cp"]
            with _sf_conn(cp) as c:
                c.cursor().execute(f'CREATE DATABASE "{loc["database"]}"')
            text = profile_yaml(self._profile_name(), subj.adapter, self.threads, account=cp["account"],
                                account_env=cp["account_env"], user=cp["user"], user_env=cp["user_env"],
                                role=cp["role"], role_env=cp["role_env"], warehouse=cp["warehouse"],
                                warehouse_env=cp["warehouse_env"], password=cp["password"],
                                password_env=cp["password_env"],
                                database=loc["database"], schema=loc["schema"])
        elif loc["kind"] == "pg":
            cp = loc["cp"]
            if not loc["shared"]:  # a shared database: dbt creates the run's schema itself
                with _conn(cp, cp["maintdb"]) as c:
                    c.execute(f'CREATE DATABASE "{run}"')
            text = profile_yaml(self._profile_name(), subj.adapter, self.threads, host=cp["host"],
                                port=cp["port"], user=cp["user"], user_env=cp["user_env"], password=cp["password"],
                                password_env=cp["password_env"], sslmode=cp["sslmode"],
                                sslrootcert=cp["sslrootcert"], dbname=loc["dbname"],
                                # a run with a database of its own is profiled in that one
                                dbname_env=cp["maintdb_env"] if loc["shared"] else None, schema=loc["schema"])
        else:
            if not loc["shared"]:
                os.makedirs(os.path.dirname(loc["path"]), exist_ok=True)
            text = profile_yaml(self._profile_name(), subj.adapter, self.threads,
                                path=loc["path"], path_env=loc.get("path_env"), schema=loc["schema"])
        os.makedirs(self.profiles_dir, exist_ok=True)
        with open(os.path.join(self.profiles_dir, "profiles.yml"), "w") as fh:
            fh.write(text)

    def _fresh_project(self, run: str) -> None:
        """Point dbt at a pristine copy of the journey's project for this run. A step
        may edit the project (dbt-autofix does), and no run may see another's edits."""
        import shutil

        dst = os.path.join(self.work_dir, "projects", run)
        shutil.copytree(self._src_project, dst)
        self.project_dir = dst

    def fresh(self, subject) -> None:
        self._db = "j_" + uuid.uuid4().hex[:8]
        self._fresh_project(self._db)
        self._start(subject, self._db)
        self._built = {}
        if self.server_version is None:
            self.server_version = self._version(subject)
        if self.dbt_version is None:
            try:
                _, out, _ = run_with_timeout([getattr(subject, "dbt_bin", "dbt"), "--version"], 120)
                self.dbt_version = dbt_version(out)
            except Exception:  # the version is a label: never fail a run over it
                pass

    def _version(self, subj):
        """What the subject's server says it is; None if it cannot be asked."""
        try:
            loc = self._loc(subj, self._db)
            if loc["kind"] == "ch":
                return "ClickHouse " + str(_ch_client(loc["cp"]).command("SELECT version()"))
            if loc["kind"] == "trino":
                cur = _trino_conn(loc["cp"]).cursor()
                cur.execute("SELECT version()")
                return "Trino " + str(cur.fetchone()[0])
            if loc["kind"] == "spark":
                cur = _spark_conn(loc["cp"]).cursor()
                cur.execute("SELECT version()")
                return "Spark " + str(cur.fetchone()[0]).split()[0]
            if loc["kind"] == "sf":
                with _sf_conn(loc["cp"]) as c:
                    return "Snowflake " + str(c.cursor().execute("SELECT CURRENT_VERSION()").fetchone()[0])
            if loc["kind"] == "duck":
                con = self._duck(loc)
                try:
                    return "DuckDB " + con.execute("select version()").fetchone()[0]
                finally:
                    con.close()
            with _conn(loc["cp"], loc["dbname"] if not loc["shared"] else loc["cp"]["maintdb"]) as c:
                return c.execute("select version()").fetchone()[0]
        except Exception:
            return None

    def _record_built(self, into: dict, target_schema: str) -> None:
        import json

        target = os.path.join(self.project_dir, "target")
        try:
            with open(os.path.join(target, "run_results.json")) as fh:
                results = json.load(fh)
        except (OSError, ValueError):
            return
        try:
            with open(os.path.join(target, "manifest.json")) as fh:
                manifest = json.load(fh)
        except (OSError, ValueError):
            manifest = None
        fold = self._loc(self.subject, self._db)["kind"] == "sf" if self._db else False
        for rel in built_relations(results, manifest):
            into[canonical_key(rel, target_schema, fold_case=fold)] = rel

    def build_reference(self, journey) -> None:
        """Run the journey once on the reference and keep what it built.

        Every run's outputs are compared with this one build. On the reference
        itself, that comparison is the negative control.
        """
        self._ref_db = "ref_" + uuid.uuid4().hex[:8]
        self._fresh_project(self._ref_db)
        self._start(self.reference, self._ref_db)
        self._db = self._ref_db
        self._ref_built = {}
        schema = self._loc(self.reference, self._ref_db)["schema"]
        steps = [st for ph in journey.phases for st in ph.steps]
        from journeys.load import applies

        for i, st in enumerate(steps):
            if not applies(st, self.reference):
                continue
            ok = self.exec_step(self.reference, st, f"ref{i}").exit_code == 0
            self._record_built(self._ref_built, schema)
            if not ok:
                return f"stopped at step {i + 1}"
        return "completed"

    def exec_step(self, subject, step, index):
        from journeys.run import StepExec

        cmd = dbt_cmd(step.cmd, self.profiles_dir, self.project_dir, getattr(subject, "dbt_bin", "dbt"))
        # Any dbt but the runner image's own v1. A v1 in a dbt image comes here too: it has no drivers folder, so
        # dbt2_env leaves its environment alone.
        dbt2 = step.cmd[:1] == ["dbt"] and cmd[0] != "dbt"
        # Not every command writes run_results.json (debug, deps); never read a stale one.
        try:
            os.remove(os.path.join(self.project_dir, "target", "run_results.json"))
        except OSError:
            pass
        code, out, timed_out = run_with_timeout(cmd, self.step_timeout, cwd=self.project_dir,
                                                env=dbt2_env(os.environ, drivers_for(cmd[0])) if dbt2 else None)
        if self._db != self._ref_db:
            self._record_built(self._built, self._loc(subject, self._db)["schema"])
        from journeys.run import redact_text

        out = redact_text(out, self.secrets)  # a log never carries a credential
        os.makedirs(self.log_dir, exist_ok=True)
        log = os.path.join(self.log_dir, f"{subject.id}.{self._db}.{index}.log")
        with open(log, "w") as fh:
            fh.write(out)
        evidence = {"log": os.path.basename(log)}
        if code != 0:
            evidence["tail"] = output_tail(_ANSI.sub("", out))
        if timed_out:
            evidence["timeout"] = f"killed after {self.step_timeout}s"
        crashes = count_crashes(out)
        if crashes:
            evidence["crash"] = True
        if step.cmd[:2] == ["dbt", "deps"]:  # which package versions this run really installed
            lock = os.path.join(self.project_dir, "package-lock.yml")
            if os.path.exists(lock):
                with open(lock) as fh:
                    evidence["packages"] = parse_package_lock(fh.read())
        return StepExec(exit_code=code, crash_count=crashes, evidence=evidence, nodes=self._nodes(subject))

    def _nodes(self, subject):
        """The nodes this step's dbt command ran (journeys.parts), or None when it wrote
        no run_results.json. exec_step removes any older one first, so a file here is fresh.
        Its messages are redacted here, before anything cuts them."""
        import json

        from journeys.run import _redact

        target = os.path.join(self.project_dir, "target")
        try:
            with open(os.path.join(target, "run_results.json")) as fh:
                results = json.load(fh)
        except (OSError, ValueError):
            return None
        try:
            with open(os.path.join(target, "manifest.json")) as fh:
                manifest = json.load(fh)
        except (OSError, ValueError):
            manifest = None
        loc = self._loc(subject, self._db)
        nodes = node_results(results, manifest, loc["schema"], fold_case=loc["kind"] == "sf")
        return {key: {**node, "message": _redact(node["message"], self.secrets)} for key, node in nodes.items()}

    # -- reading tables ----------------------------------------------------
    def _duck(self, loc):
        import duckdb

        return duckdb.connect(loc["path"]) if loc["shared"] else duckdb.connect(loc["path"], read_only=True)

    def _table(self, subj, run, rel, cons=None) -> Table:
        loc = self._loc(subj, run)
        if loc["kind"] == "ch":
            client = _ch_client(loc["cp"])
            name = ".".join(f"`{p}`" for p in rel.split("."))
            res = client.query("SELECT * FROM " + name)
            columns, types = ch_columns(res, lambda: client.query("DESCRIBE TABLE " + name).result_rows)
            rows = [{col: str(v) for col, v in zip(columns, r)} for r in res.result_rows]
            return Table(columns=columns, types=types, rows=rows)
        if loc["kind"] == "sf":
            return self._sf_table(loc, rel)
        if loc["kind"] == "trino":
            cur = _trino_conn(loc["cp"]).cursor()
            cur.execute("SELECT * FROM " + ".".join(f'"{p}"' for p in rel.split(".")))
            rows_raw = cur.fetchall()
            columns = [d[0] for d in cur.description]
            types = {d[0]: trino_type(d[1]) for d in cur.description}
            rows = [{col: trino_value(v, types[col]) for col, v in zip(columns, r)} for r in rows_raw]
            return Table(columns=columns, types=types, rows=rows)
        if loc["kind"] == "spark":
            cur = _spark_conn(loc["cp"]).cursor()
            schema, _, table = rel.partition(".")
            cur.execute(f"DESCRIBE `{schema}`.`{table}`")
            described = {}
            for name, dtype, *_ in cur.fetchall():
                if not name or name.startswith("#"):
                    break  # partition and detail sections follow the columns
                described[name] = dtype
            cur.execute(f"SELECT * FROM `{schema}`.`{table}`")
            rows_raw = cur.fetchall()
            columns = [d[0].split(".")[-1] for d in cur.description]
            types = {col: spark_type(described.get(col, "")) for col in columns}
            rows = [{col: str(v) for col, v in zip(columns, r)} for r in rows_raw]
            return Table(columns=columns, types=types, rows=rows)
        quoted = ".".join(f'"{p}"' for p in rel.split("."))
        if loc["kind"] == "pg":
            cp = loc["cp"]
            with _conn(cp, loc["dbname"]) as c, c.cursor() as cur:
                cur.execute(f"SELECT * FROM {quoted}")
                columns = [d.name for d in cur.description]
                types = {d.name: _oid_type(d.type_code) for d in cur.description}
                rows = [{col: str(v) for col, v in zip(columns, r)} for r in cur.fetchall()]
            return Table(columns=columns, types=types, rows=rows)
        if cons is None:
            cons = {}
        if loc["path"] not in cons:
            cons[loc["path"]] = self._duck(loc)
        con = cons[loc["path"]]
        cur = con.execute(f"SELECT * FROM {quoted}")
        columns = [d[0] for d in cur.description]
        types = {d[0]: duck_type(d[1]) for d in cur.description}
        rows = [{col: str(v) for col, v in zip(columns, r)} for r in cur.fetchall()]
        return Table(columns=columns, types=types, rows=rows)

    def _sf_table(self, loc, rel) -> Table:
        """A Snowflake table by schema.table in any case: the exact names come from
        INFORMATION_SCHEMA, then are quoted, so dbt v1's and dbt v2's names both resolve."""
        schema, _, table = rel.partition(".")
        with _sf_conn(loc["cp"], database=loc["database"]) as c:
            cur = c.cursor()
            cur.execute("SELECT TABLE_SCHEMA, TABLE_NAME FROM INFORMATION_SCHEMA.TABLES "
                        "WHERE UPPER(TABLE_SCHEMA) = %s AND UPPER(TABLE_NAME) = %s", (schema.upper(), table.upper()))
            found = cur.fetchone()
            if not found:
                raise LookupError(f"no table {rel} in {loc['database']}")
            cur.execute(f'SELECT * FROM "{found[0]}"."{found[1]}"')
            columns = [d.name for d in cur.description]
            types = {d.name: sf_type(_sf_type_name(d.type_code), d.scale)
                     for d in cur.description}
            rows = [{col: str(v) for col, v in zip(columns, r)} for r in cur.fetchall()]
        return Table(columns=columns, types=types, rows=rows)

    def fetch_table(self, subject, name: str) -> Table:
        return self._table(subject, self._db, name)

    def reference_table(self, reference, journey, name: str) -> Table:
        if self._ref_snapshot is not None:
            return self._ref_snapshot[name]
        return self._table(reference, self._ref_db, name)

    # -- a reference built once and shared (oracle reference / oracle cell) --
    def reference_snapshot(self) -> dict:
        """Every table the reference build made, as plain data, keyed by canonical name."""
        from dataclasses import asdict

        cons = {}
        try:
            return {key: asdict(self._table(self.reference, self._ref_db, rel, cons))
                    for key, rel in sorted(self._ref_built.items())}
        finally:
            for con in cons.values():
                con.close()

    def load_reference_snapshot(self, tables: dict, only_listed: bool = False) -> None:
        """Compare with a saved reference instead of building one. An empty dict
        means there is no reference: every table is "not built on the reference".
        only_listed (expected rows): a table the snapshot doesn't list, such as a
        seed or a helper model, isn't compared at all."""
        self._ref_snapshot = {key: Table(**t) for key, t in tables.items()}
        self._ref_built = {key: key for key in tables}
        self._only_listed = only_listed

    def _ref_table(self, key, cons) -> Table:
        if self._ref_snapshot is not None:
            return self._ref_snapshot[key]
        return self._table(self.reference, self._ref_db, self._ref_built[key], cons)

    def compare_outputs(self, subject) -> dict:
        """Compare every table this run built with the reference build's, under the declared rules."""
        from journeys import normalize
        from journeys.compare import compare_tables
        from journeys.run import first_line

        out, cons = {}, {}
        try:
            keys = set(self._ref_built) if getattr(self, "_only_listed", False) else set(self._built) | set(self._ref_built)
            for key in sorted(keys):
                if key not in self._built:
                    out[key] = {"equal": False, "difference": "not built on this database", "rule": None}
                    continue
                if key not in self._ref_built:
                    out[key] = {"equal": False, "difference": "not built on the reference", "rule": None}
                    continue
                try:
                    c = compare_tables(self._table(subject, self._db, self._built[key], cons),
                                       self._ref_table(key, cons),
                                       normalize.RULE_NAMES)
                    out[key] = {"equal": c.equal, "difference": c.difference, "rule": c.rule_applied,
                                "types": c.types}
                except Exception as e:  # a table we cannot read is not equal
                    out[key] = {"equal": False, "rule": None,
                                "difference": f"could not read: {first_line(e, self.secrets, 200)}"}
        finally:
            for con in cons.values():
                con.close()
        return out

    def end_run(self, subject) -> None:
        """Remove what a run left on a shared database: its own schemas, j_<id> and
        j_<id>_*, and nothing else."""
        if self._db and self._db != self._ref_db:
            self._drop_schemas(subject, self._db)

    def teardown(self) -> None:
        """After the cell: remove the reference build's schemas, ref_<id> and
        ref_<id>_*, when the answer key is a shared database."""
        if self._ref_db:
            self._drop_schemas(self.reference, self._ref_db)

    def _drop_schemas(self, subj, run: str) -> None:
        loc = self._loc(subj, run)
        if loc["kind"] == "sf":
            # A hosted account: a run's database never outlives the run, whatever the subject's teardown says.
            with _sf_conn(loc["cp"]) as c:
                c.cursor().execute(f'DROP DATABASE IF EXISTS "{loc["database"]}"')
            return
        if loc["kind"] == "trino":
            cur = _trino_conn(loc["cp"]).cursor()
            cur.execute(f"SHOW SCHEMAS FROM \"{loc['cp']['catalog']}\"")
            for (name,) in cur.fetchall():
                if name == run or name.startswith(run + "_"):
                    cur.execute(f"DROP SCHEMA IF EXISTS \"{loc['cp']['catalog']}\".\"{name}\" CASCADE")
                    cur.fetchall()
            return
        if loc["kind"] == "spark":
            cur = _spark_conn(loc["cp"]).cursor()
            cur.execute("SHOW DATABASES")
            for (name,) in cur.fetchall():
                if name == run or name.startswith(run + "_"):
                    cur.execute(f"DROP DATABASE IF EXISTS `{name}` CASCADE")
            return
        if loc["kind"] == "ch":
            client = _ch_client(loc["cp"])
            for (name,) in client.query("SELECT name FROM system.databases WHERE name = {r:String} "
                                        "OR startsWith(name, {p:String})",
                                        parameters={"r": run, "p": run + "_"}).result_rows:
                client.command(f"DROP DATABASE IF EXISTS `{name}`")
            return
        if not loc["shared"]:
            # A database per run on a hosted service (teardown: drop_database) must not
            # outlive the run. Local services are discarded with their container.
            how = (subj.teardown or {}).get("drop_database")
            if loc["kind"] == "pg" and how:
                # force (Redshift): end any session a tool left open on the run's database
                with _conn(loc["cp"], loc["cp"]["maintdb"]) as c:
                    c.execute(f'DROP DATABASE "{run}"' + (" FORCE" if how == "force" else ""))
            return
        if loc["kind"] == "duck":
            con = self._duck(loc)
            try:
                for (schema,) in con.execute(
                    "select schema_name from information_schema.schemata where catalog_name = current_database() "
                    "and (schema_name = ? or starts_with(schema_name, ?))", [run, run + "_"]).fetchall():
                    con.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            finally:
                con.close()
            return
        with _conn(loc["cp"], loc["dbname"]) as c:
            schemas = [r[0] for r in c.execute(
                # left(), not starts_with(): Redshift has no starts_with()
                "select schema_name from information_schema.schemata "
                "where schema_name = %s or left(schema_name, %s) = %s",
                [run, len(run) + 1, run + "_"]).fetchall()]
            for schema in schemas:
                c.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
