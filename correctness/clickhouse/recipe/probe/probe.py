"""The ClickHouse audit's workload and checks.

  probe.py setup   SUBJECT
  probe.py write   SUBJECT PROFILE     conformance | concurrency | faults
  probe.py remaining                   batches not yet acknowledged
  probe.py verdict SUBJECT PROFILE     prints {reference: violation count}

The answer key is a ledger of every insert attempt, kept outside ClickHouse.
A batch's rows are a function of (writer, batch), so a retry resends the same
bytes and the ledger needs no row data.

Every verdict runs twice: once on the data as the run left it, and once
after the probe plants a duplicate and a deletion in each category. A check
that does not see its planted fault makes the whole verdict fail.
"""
import json, os, random, sys, threading, time, urllib.error, urllib.parse, urllib.request

LEDGER = os.environ.get("LEDGER", "/ledger")
ROWS = 200            # rows per batch: far below max_insert_block_size, one partition
MODES = ["sync", "async_wait", "async_no_wait", "insert_select"]
PROFILES = {
    # writers, batches per writer, blind-retry share, short-timeout share, modes
    "conformance": dict(writers=1, batches=48, blind=1.0, short=0.0, modes=MODES),
    "concurrency": dict(writers=8, batches=40, blind=0.5, short=0.0, modes=MODES),
    "faults":      dict(writers=6, batches=10**6, blind=0.3, short=0.2, modes=MODES, split=True),
}
BOTH = "SELECT w, b, count() FROM (SELECT w, b FROM t.src UNION ALL SELECT w, b FROM t.src_nw) GROUP BY w, b"
DIFF = set()     # batches whose view output differs, for the run log
TABLES = ["src", "src_nw", "copy", "agg", "agg2", "per", "per2"]


def nodes(subject):
    _, ver, topo = subject.split(".")          # clickhouse.v26_11.replicated
    v = ver[1:].replace("_", "")
    return [f"ch-{v}-a", f"ch-{v}-b"] if topo == "replicated" else [f"ch-{v}-s"]


def q(node, sql, data=None, timeout=30, **settings):
    """One statement over HTTP. Returns the body. Raises on any failure."""
    url = f"http://{node}:8123/?" + urllib.parse.urlencode({"query": sql, **settings})
    req = urllib.request.Request(url, data=data if data is not None else b"", method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode()
            if r.headers.get("X-ClickHouse-Exception-Code"):
                raise RuntimeError(body[-300:])
            return body
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode(errors='replace')[:300]}") from None


def rows(node, sql, **kw):
    return [l.split("\t") for l in q(node, sql + " FORMAT TSV", **kw).splitlines()]


def patiently(fn, seconds=120):
    """Retry a setup or verdict step while the cluster recovers."""
    end, err = time.time() + seconds, None
    while time.time() < end:
        try:
            return fn()
        except Exception as e:      # noqa: BLE001
            err = e
            time.sleep(1)
    raise RuntimeError(f"gave up after {seconds}s: {err}")


# ---------------------------------------------------------------- schema

def setup(subject):
    ns = nodes(subject)
    repl = len(ns) > 1
    os.makedirs(LEDGER, exist_ok=True)
    for f in os.listdir(LEDGER):
        os.remove(os.path.join(LEDGER, f))

    def engine(kind, name):
        if repl:
            return f"Replicated{kind}('/t/{name}', '{{replica}}')"
        return f"{kind}()"
    window = "" if repl else " SETTINGS non_replicated_deduplication_window = 10000"
    ddl = [
        "DROP DATABASE IF EXISTS t SYNC",
        "CREATE DATABASE t",
        f"CREATE TABLE t.src (id UInt64, w UInt32, b UInt32, k UInt32, v Int64) ENGINE = {engine('MergeTree','src')} ORDER BY id{window}",
        # Under faults, fire-and-forget inserts go to a table with no views. The
        # server acknowledges them before the flush, so a crash between the
        # source write and a view write leaves the client nothing to retry,
        # and the docs promise nothing for them ("no guarantee the data will
        # be persisted"). The view checks judge only inserts a client can retry.
        f"CREATE TABLE t.src_nw (id UInt64, w UInt32, b UInt32, k UInt32, v Int64) ENGINE = {engine('MergeTree','src_nw')} ORDER BY id{window}",
        f"CREATE TABLE t.copy (id UInt64, v2 Int64) ENGINE = {engine('MergeTree','copy')} ORDER BY id{window}",
        f"CREATE TABLE t.agg (k UInt32, c UInt64, s Int64) ENGINE = {engine('SummingMergeTree','agg')} ORDER BY k{window}",
        f"CREATE TABLE t.agg2 (m UInt64, c UInt64) ENGINE = {engine('SummingMergeTree','agg2')} ORDER BY m{window}",
        f"CREATE TABLE t.per (wb UInt64, c UInt64) ENGINE = {engine('MergeTree','per')} ORDER BY wb{window}",
        f"CREATE TABLE t.per2 (wb UInt64, c UInt64) ENGINE = {engine('MergeTree','per2')} ORDER BY wb{window}",
        # A plain copy, an aggregate, and a view chained on the copy. Every
        # batch produces the same aggregate block, so a deduplication that
        # hashed the view's output alone would drop all but the first.
        "CREATE MATERIALIZED VIEW t.mv_copy TO t.copy AS SELECT id, v * 2 AS v2 FROM t.src",
        "CREATE MATERIALIZED VIEW t.mv_agg TO t.agg AS SELECT k, count() AS c, sum(v) AS s FROM t.src GROUP BY k",
        # One aggregate row per batch, from the source and from the copy. They
        # name the batch whose view output is missing or doubled.
        "CREATE MATERIALIZED VIEW t.mv_per TO t.per AS SELECT intDiv(id, 10000) AS wb, count() AS c FROM t.src GROUP BY wb",
        "CREATE MATERIALIZED VIEW t.mv_per2 TO t.per2 AS SELECT intDiv(id, 10000) AS wb, count() AS c FROM t.copy GROUP BY wb",
        "CREATE MATERIALIZED VIEW t.mv_agg2 TO t.agg2 AS SELECT id % 10 AS m, count() AS c FROM t.copy GROUP BY m",
    ]
    # Drop on every replica before creating on any: a replica created while
    # another still holds the old table would copy the old rows from it.
    for n in ns:
        patiently(lambda: q(n, ddl[0]))
    for n in ns:
        for s in ddl[1:]:
            patiently(lambda: q(n, s))
    print(f"setup: {subject} on {ns}", file=sys.stderr)


# ---------------------------------------------------------------- batches

def base(w, b):
    return w * 10**9 + b * 10**4


def batch_tsv(w, b):
    return "".join(f"{base(w,b)+i}\t{w}\t{b}\t{i % 8}\t{(i * 7) % 13 - 6}\n" for i in range(ROWS)).encode()


def send(node, w, b, mode, timeout, table="t.src"):
    if mode == "insert_select":
        sql = (f"INSERT INTO t.src SELECT {base(w,b)} + number AS id, {w} AS w, {b} AS b, "
               f"number % 8 AS k, toInt64((number * 7) % 13) - 6 AS v FROM numbers({ROWS}) ORDER BY ALL")
        return q(node, sql, timeout=timeout, async_insert=0)
    s = {"sync": dict(async_insert=0),
         "async_wait": dict(async_insert=1, wait_for_async_insert=1),
         "async_no_wait": dict(async_insert=1, wait_for_async_insert=0)}[mode]
    return q(node, f"INSERT INTO {table} FORMAT TSV", data=batch_tsv(w, b), timeout=timeout, **s)


class Ledger:
    def __init__(self):
        self.f = open(os.path.join(LEDGER, "attempts.jsonl"), "a")
        self.lock = threading.Lock()

    def add(self, **rec):
        with self.lock:
            self.f.write(json.dumps(rec) + "\n")
            self.f.flush()
            os.fsync(self.f.fileno())


def read_ledger():
    path = os.path.join(LEDGER, "attempts.jsonl")
    out = []
    if os.path.exists(path):
        for line in open(path):
            if line.endswith("\n"):
                out.append(json.loads(line))
    return out


# ---------------------------------------------------------------- workload

def writer(w, subject, p, led, stop, seed):
    rnd = random.Random(seed * 1000 + w)
    ns = nodes(subject)
    for b in range(p["batches"]):
        if stop():
            return
        mode = p["modes"][(w + b) % len(p["modes"])]
        led.add(ev="start", w=w, b=b, mode=mode)
        acked = fails = 0
        blind = 1 if rnd.random() < p["blind"] else 0
        while acked < 1 + blind:
            node = rnd.choice(ns)
            # The first attempt uses the batch's mode. A retry of a sync or
            # async_wait batch may switch between those two. insert_select and
            # async_no_wait keep their mode.
            m = mode
            if acked + fails > 0 and mode in ("sync", "async_wait"):
                m = rnd.choice(["sync", "async_wait"])
            short = rnd.random() < p["short"]
            try:
                send(node, w, b, m, 0.25 if short else 15, "t.src_nw" if m == "async_no_wait" and p.get("split") else "t.src")
                acked += 1
                led.add(ev="ack", w=w, b=b, mode=m, node=node)
            except Exception as e:      # noqa: BLE001
                fails += 1
                led.add(ev="fail", w=w, b=b, mode=m, node=node, short=short, err=str(e)[:120])
                time.sleep(rnd.uniform(0.05, 0.4))
        led.add(ev="done", w=w, b=b)


def reader(subject, led, stop):
    """Looks for a batch that is visible in part: an atomicity violation."""
    rnd = random.Random(1)
    while not stop():
        n = rnd.choice(nodes(subject))
        try:
            bad = rows(n, f"SELECT w, b, count() FROM t.src GROUP BY w, b HAVING count() % {ROWS} != 0", timeout=5)
            led.add(ev="read", node=n, partial=len(bad), sample=bad[:3])
        except Exception:               # noqa: BLE001
            pass
        time.sleep(0.2)


def write(subject, profile, seed):
    p = PROFILES[profile]
    led = Ledger()
    flag = os.path.join(LEDGER, "stop")
    stop = lambda: os.path.exists(flag)     # noqa: E731
    done = threading.Event()
    rd = threading.Thread(target=reader, args=(subject, led, lambda: done.is_set()), daemon=True)
    rd.start()
    ws = [threading.Thread(target=writer, args=(w, subject, p, led, stop, seed)) for w in range(1, p["writers"] + 1)]
    [t.start() for t in ws]
    [t.join() for t in ws]
    done.set()
    rd.join(5)
    led.add(ev="writers_finished")
    print("write: finished", file=sys.stderr)


def remaining():
    led = read_ledger()
    if any(r["ev"] == "writers_finished" for r in led):
        return 0
    started = {(r["w"], r["b"]) for r in led if r["ev"] == "start"}
    done = {(r["w"], r["b"]) for r in led if r["ev"] == "done"}
    return max(1, len(started - done))


# ---------------------------------------------------------------- verdict

def settle(subject):
    ns = nodes(subject)
    for n in ns:
        patiently(lambda: q(n, "SYSTEM FLUSH ASYNC INSERT QUEUE", timeout=60))
    if len(ns) > 1:
        for _ in range(2):
            for n in ns:
                for t in TABLES:
                    patiently(lambda: q(n, f"SYSTEM SYNC REPLICA t.{t}", timeout=120), 300)


def facts(subject):
    """What the ledger says happened to each batch."""
    b = {}
    partial = 0
    for r in read_ledger():
        if r["ev"] == "read":
            partial += r["partial"]
            continue
        if "b" not in r:
            continue
        x = b.setdefault((r["w"], r["b"]), dict(modes=set(), nodes=set(), acks=[], fails=0, attempts=0, mode=None, log=[]))
        if r["ev"] in ("ack", "fail"):
            x["log"].append(f"{r['ev']}:{r['mode']}@{r['node'][-1]}" + (":short" if r.get("short") else "") + (" " + r.get("err", "")[:60] if r["ev"] == "fail" else ""))
        if r["ev"] == "start":
            x["mode"] = r["mode"]
        elif r["ev"] in ("ack", "fail"):
            x["attempts"] += 1
            x["modes"].add(r["mode"])
            x["nodes"].add(r["node"])
            if r["ev"] == "ack":
                x["acks"].append(r["mode"])
            else:
                x["fails"] += 1
    return b, partial


def measure(subject, batches, perturb=False):
    """Violation counts per reference, read from every node."""
    ns = nodes(subject)
    repl = len(ns) > 1
    cats = categories(batches, repl)
    v = {k: 0 for k in cats}
    v.update({"mv.equals_recompute_after_retry": 0, "dedup.mv_targets": 0, "mv.incremental": 0,
              "mv.chained": 0, "mv.aggregating": 0, "ingest.protocol.http": 0})
    for n in ns:
        got = {(int(w), int(b)): int(c) for w, b, c in rows(n, BOTH)}
        for key, (members, excess, missing) in cats.items():
            for wb in members:
                c = got.get(wb, 0)
                if excess:
                    v[key] += max(0, c - ROWS)
                if missing and (missing is True or missing(batches[wb])):
                    v[key] += max(0, ROWS - c)
        # Rows of a batch nobody sent.
        v["ingest.protocol.http"] += sum(c for wb, c in got.items() if wb not in batches)
        one = lambda s: int(q(n, s).strip() or 0)     # noqa: E731
        dup_copy = one("SELECT count() FROM (SELECT id FROM t.copy GROUP BY id HAVING count() > 1)")
        copy_diff = one("SELECT count() FROM (SELECT id, v * 2 AS v2 FROM t.src EXCEPT SELECT id, v2 FROM t.copy)") + \
            one("SELECT count() FROM (SELECT id, v2 FROM t.copy EXCEPT SELECT id, v * 2 FROM t.src)")
        agg_diff = one("SELECT count() FROM (SELECT k, count() AS c, sum(v) AS s FROM t.src GROUP BY k) AS r "
                       "FULL JOIN (SELECT k, sum(c) AS c, sum(s) AS s FROM t.agg GROUP BY k) AS a USING k "
                       "WHERE r.c != a.c OR r.s != a.s")
        agg_over = one("SELECT count() FROM (SELECT k, count() AS c FROM t.src GROUP BY k) AS r "
                       "FULL JOIN (SELECT k, sum(c) AS c FROM t.agg GROUP BY k) AS a USING k WHERE a.c > r.c")
        agg2_diff = one("SELECT count() FROM (SELECT id % 10 AS m, count() AS c FROM t.copy GROUP BY m) AS r "
                        "FULL JOIN (SELECT m, sum(c) AS c FROM t.agg2 GROUP BY m) AS a USING m WHERE r.c != a.c")
        per = {}
        for tbl in ("per", "per2"):
            src_tbl = "src" if tbl == "per" else "copy"
            bad = rows(n, f"SELECT wb, r.c, a.c FROM (SELECT intDiv(id, 10000) AS wb, count() AS c FROM t.{src_tbl} GROUP BY wb) AS r "
                          f"FULL JOIN (SELECT wb, sum(c) AS c FROM t.{tbl} GROUP BY wb) AS a USING wb WHERE r.c != a.c ORDER BY wb")
            per[tbl] = bad
            if bad and not perturb:
                print(f"{n} {tbl}: {len(bad)} batches differ (batch, rows in {src_tbl}, rows in {tbl}):", bad[:12], file=sys.stderr)
                DIFF.update((int(x[0]) // 10**5, int(x[0]) % 10**5) for x in bad)
        agg_diff += len(per["per"])
        agg2_diff += len(per["per2"])
        agg_over += sum(1 for x in per["per"] + per["per2"] if int(x[2]) > int(x[1]))
        v["dedup.mv_targets"] += dup_copy + agg_over
        v["mv.incremental"] += copy_diff
        v["mv.aggregating"] += agg_diff
        v["mv.chained"] += agg2_diff
        v["mv.equals_recompute_after_retry"] += copy_diff + agg_diff + agg2_diff
    if repl:
        diverged = 0
        # Summing tables are compared after summing, so that replicas whose
        # merges ran at different times still compare equal.
        canon = {"src": "SELECT * FROM t.src", "copy": "SELECT * FROM t.copy",
                 "src_nw": "SELECT * FROM t.src_nw",
                 "agg": "SELECT k, sum(c) AS c, sum(s) AS s FROM t.agg GROUP BY k",
                 "agg2": "SELECT m, sum(c) AS c FROM t.agg2 GROUP BY m",
                 "per": "SELECT wb, sum(c) AS c FROM t.per GROUP BY wb", "per2": "SELECT wb, sum(c) AS c FROM t.per2 GROUP BY wb"}
        for t in TABLES:
            sums = []
            for i, n in enumerate(ns):
                # The control drops one row from one side of the comparison.
                where = f" WHERE h != (SELECT min(cityHash64(*)) FROM ({canon[t]}))" if perturb and i == 0 else ""
                sums.append(q(n, f"SELECT count(), sum(h) FROM (SELECT cityHash64(*) AS h FROM ({canon[t]})){where}").strip())
            diverged += len(set(sums)) - 1
        v["replication.converges"] = diverged
        v["replication.replicated_merge_tree"] = diverged
    return v


def categories(batches, repl):
    """reference -> (batches it judges, counts excess rows, counts missing rows)."""
    every = list(batches)
    def only(pred):     # noqa: E306
        return [wb for wb, x in batches.items() if pred(x)]
    acked = lambda x, m: m in x["acks"]                          # noqa: E731
    c = {
        "dedup.retry_adds_nothing": (only(lambda x: x["attempts"] > 1), True, False),
        "dedup.block_hash": (every, True, False),
        "dedup.cross_mode": (only(lambda x: len(x["modes"]) > 1), True, True),
        "dedup.async_per_query": (only(lambda x: x["modes"] <= {"async_wait", "async_no_wait"} and x["attempts"] > 1), True,
                                  lambda x: "async_wait" in x["acks"]),   # a no_wait acknowledgment promises no durability
        "ingest.insert.sync": (only(lambda x: acked(x, "sync")), False, True),
        "ingest.insert.async_wait": (only(lambda x: acked(x, "async_wait")), False, True),
        "ingest.async_ack_durable": (only(lambda x: acked(x, "async_wait")), False, True),
        "ingest.insert.select": (only(lambda x: acked(x, "insert_select")), False, True),
        "ingest.insert.async_no_wait": (only(lambda x: acked(x, "async_no_wait")), True, False),
        "ingest.block_atomic": (only(lambda x: x["acks"] and x["acks"] != ["async_no_wait"] * len(x["acks"])), False, True),
    }
    for m in MODES:
        # A retry in this mode adds nothing; an acknowledged batch is whole,
        # except async_no_wait, whose acknowledgment promises no durability.
        c[f"insert.mode/{m}"] = (only(lambda x, m=m: x["mode"] == m and x["attempts"] > 1), True, m != "async_no_wait")
    if repl:
        c["dedup.any_replica"] = (only(lambda x: len(x["nodes"]) > 1), True, False)
    return c


def plant(subject, batches):
    """Corrupt the data so that every check has something to find."""
    ns = nodes(subject)
    n = ns[0]
    cats = categories(batches, len(ns) > 1)
    dup, cut = set(), set()
    for key, (members, excess, missing) in cats.items():
        members = sorted(members)
        if excess and not dup & set(members):
            dup.add(next(wb for wb in members if wb not in cut))
        if missing and not cut & set(members):
            cut.add(next(wb for wb in members if wb not in dup))
    for w, b in dup:      # the same batch again, with deduplication switched off
        q(n, "INSERT INTO t.src FORMAT TSV", data=batch_tsv(w, b), async_insert=0, deduplicate_insert="disable",
          deduplicate_blocks_in_dependent_materialized_views=0)
    for w, b in cut:      # half of a batch removed from the source table only
        q(n, f"ALTER TABLE t.src DELETE WHERE w = {w} AND b = {b} AND id % 2 = 0", mutations_sync=2, timeout=120)
    # One row removed from the copy, which the chained view never sees.
    first = q(n, "SELECT min(id) FROM t.copy").strip()
    q(n, f"ALTER TABLE t.copy DELETE WHERE id = {first}", mutations_sync=2, timeout=120)
    # A row for a batch nobody sent.
    q(n, "INSERT INTO t.src FORMAT TSV", data=b"7\t0\t0\t0\t0\n", async_insert=0)
    if len(ns) > 1:
        for t in TABLES:
            for x in ns:
                patiently(lambda: q(x, f"SYSTEM SYNC REPLICA t.{t}", timeout=120))
    print(f"control: duplicated {sorted(dup)}, cut {sorted(cut)}", file=sys.stderr)


def verdict(subject, profile):
    patiently(lambda: settle(subject), 600)
    batches, partial = facts(subject)
    repl = len(nodes(subject)) > 1
    cats = categories(batches, repl)
    log = lambda *a: print(*a, file=sys.stderr)       # noqa: E731

    # A check that exercised nothing is an error, not a pass.
    empty = [k for k, (members, _, _) in cats.items() if len(members) < 2]
    fails = sum(x["fails"] for x in batches.values())
    log(f"exercised: {len(batches)} batches, {sum(x['attempts'] for x in batches.values())} attempts, "
        f"{fails} failed attempts, " + ", ".join(f"{k}={len(m[0])}" for k, m in cats.items()))
    if empty:
        sys.exit(f"error: no batches exercised {empty}")
    if profile == "faults" and fails < 10:
        sys.exit(f"error: only {fails} attempts failed, so the faults interrupted too little")

    real = patiently(lambda: measure(subject, batches))
    real["ingest.block_atomic"] += partial
    for k, n in real.items():
        if n:
            log(f"VIOLATION {k}: {n}")
    if any(real.values()):
        for n in nodes(subject):
            got = {(int(w), int(b)): int(c) for w, b, c in rows(n, BOTH)}
            off = {wb: got.get(wb, 0) for wb in batches if got.get(wb, 0) != ROWS and batches[wb]["acks"]}
            log(n, f"acknowledged batches without exactly {ROWS} rows in src:", dict(list(off.items())[:12]))
            DIFF.update(off)
        for wb in sorted(DIFF)[:15]:
            log(f"history of batch {wb}: {batches[wb]['log']}" if wb in batches else f"batch {wb} was never sent")

    plant(subject, batches)
    control = patiently(lambda: measure(subject, batches, perturb=True))
    blind = [k for k, n in control.items() if n == 0]
    log("control:", json.dumps(control))
    if blind:
        sys.exit(f"error: the planted faults went unseen by {blind}")
    print(json.dumps(real))


# ---------------------------------------------------------------- quorum

QROWS = 50
QPROFILES = {"conformance": dict(writers=1, readers=1, batches=40, short=0.0),
             "concurrency": dict(writers=4, readers=4, batches=30, short=0.0),
             "faults": dict(writers=4, readers=4, batches=10**6, short=0.2)}
QSET = dict(insert_quorum=2, insert_quorum_parallel=0, insert_quorum_timeout=5000, async_insert=0)


def nodes3(subject):
    a, b = nodes(subject)
    return [a, b, a[:-1] + "c"]


def qbatch(w, b):
    return "".join(f"{base(w,b)+i}\t{w}\t{b}\n" for i in range(QROWS)).encode()


def quorum_setup(subject):
    os.makedirs(LEDGER, exist_ok=True)
    for f in os.listdir(LEDGER):
        os.remove(os.path.join(LEDGER, f))
    ns = nodes3(subject)
    for n in ns:
        patiently(lambda: q(n, "DROP DATABASE IF EXISTS t SYNC"))
    for n in ns:
        patiently(lambda: q(n, "CREATE DATABASE t"))
        patiently(lambda: q(n, "CREATE TABLE t.q (id UInt64, w UInt32, b UInt32) "
                               "ENGINE = ReplicatedMergeTree('/t/q', '{replica}') ORDER BY id"))


def quorum_write(subject, profile, seed):
    """Quorum writers, and readers that ask for sequential consistency.

    A reader notes which batches were acknowledged before its read began. The
    read must return every one of them whole, or fail."""
    p = QPROFILES[profile]
    ns = nodes3(subject)
    led = Ledger()
    acked, lock = set(), threading.Lock()
    flag = os.path.join(LEDGER, "stop")
    done = threading.Event()

    def writer(w):
        rnd = random.Random(seed * 1000 + w)
        for b in range(p["batches"]):
            if os.path.exists(flag):
                return
            led.add(ev="start", w=w, b=b, mode="quorum")
            while True:
                n = rnd.choice(ns)
                try:
                    q(n, "INSERT INTO t.q FORMAT TSV", data=qbatch(w, b), timeout=0.25 if rnd.random() < p["short"] else 15, **QSET)
                    t = time.monotonic()
                    with lock:
                        acked.add((w, b))
                    led.add(ev="ack", w=w, b=b, mode="quorum", node=n, t=t)
                    break
                except Exception as e:      # noqa: BLE001
                    led.add(ev="fail", w=w, b=b, mode="quorum", node=n, err=str(e)[:120])
                    time.sleep(rnd.uniform(0.05, 0.3))
            led.add(ev="done", w=w, b=b)

    def reader(r):
        rnd = random.Random(seed * 1000 + 500 + r)
        while not done.is_set():
            n = rnd.choice(ns)
            with lock:
                before = set(acked)
            t0 = time.monotonic()       # taken after the snapshot: every batch in it was acknowledged earlier
            try:
                got = {(int(w), int(b)): int(c) for w, b, c in
                       rows(n, "SELECT w, b, count() FROM t.q GROUP BY w, b", timeout=5, select_sequential_consistency=1)}
                stale = sorted(wb for wb in before if got.get(wb, 0) < QROWS)
                led.add(ev="seqread", node=n, before=len(before), stale=len(stale), sample=stale[:3], t0=t0,
                        counts=[got.get(wb, 0) for wb in stale[:3]])
            except Exception as e:          # noqa: BLE001
                led.add(ev="seqread_refused", node=n, err=str(e)[:100])
            time.sleep(rnd.uniform(0.02, 0.15))

    rs = [threading.Thread(target=reader, args=(r,), daemon=True) for r in range(p["readers"])]
    ws = [threading.Thread(target=writer, args=(w,)) for w in range(1, p["writers"] + 1)]
    [t.start() for t in rs + ws]
    [t.join() for t in ws]
    time.sleep(1)
    done.set()
    [t.join(6) for t in rs]
    led.add(ev="writers_finished")


def quorum_verdict(subject, profile):
    log = lambda *a: print(*a, file=sys.stderr)       # noqa: E731
    alive = []
    for n in nodes3(subject):
        try:
            q(n, "SELECT 1", timeout=3)
            alive.append(n)
        except Exception:               # noqa: BLE001
            pass
    if len(alive) != 2:
        sys.exit(f"error: expected one lost replica and two alive, found alive={alive}")
    for n in alive:                     # a survivor fetches what it lacks from the other
        try:
            patiently(lambda: q(n, "SYSTEM SYNC REPLICA t.q", timeout=60), 90)
        except Exception as e:          # noqa: BLE001
            log(f"{n}: SYNC REPLICA did not finish: {e}")
    led = read_ledger()
    acked = sorted({(r["w"], r["b"]) for r in led if r["ev"] == "ack"})
    fails = sum(1 for r in led if r["ev"] == "fail")
    reads = [r for r in led if r["ev"] == "seqread"]
    refused = sum(1 for r in led if r["ev"] == "seqread_refused")
    stale = sum(r["stale"] for r in reads)
    log(f"exercised: {len(acked)} acknowledged quorum inserts, {fails} failed attempts, {len(reads)} sequential reads "
        f"({sum(1 for r in reads if r['before'])} after an acknowledgment), {refused} refused or failed reads, survivors {alive}")
    if len(acked) < 10 or sum(1 for r in reads if r["before"]) < 20:
        sys.exit("error: too few acknowledged inserts or sequential reads")
    if profile == "faults" and fails < 10:
        sys.exit(f"error: only {fails} attempts failed, so the faults interrupted too little")

    def lost():
        n_lost = 0
        for n in alive:
            got = {(int(w), int(b)): int(c) for w, b, c in rows(n, "SELECT w, b, count() FROM t.q GROUP BY w, b")}
            miss = {wb: got.get(wb, 0) for wb in acked if got.get(wb, 0) < QROWS}
            if miss:
                log(f"{n}: acknowledged batches short of {QROWS} rows:", dict(list(miss.items())[:10]))
            n_lost += sum(QROWS - c for c in miss.values())
        return n_lost
    real_lost = patiently(lost)
    acks = {(r["w"], r["b"]): r for r in led if r["ev"] == "ack"}
    for r in reads:
        if r["stale"]:
            a = acks[tuple(r["sample"][0])]
            log(f"STALE READ on {r['node']}: {r['stale']} acknowledged batches missing, e.g. batch {r['sample'][0]} "
                f"(rows returned {r['counts'][0]}), inserted through {a['node']} and acknowledged "
                f"{(r['t0'] - a['t']) * 1000:.1f} ms before the read began; attempts: "
                + str([(x["ev"], x["node"][-1], x.get("err", "")[:90]) for x in led
                       if x["ev"] in ("ack", "fail") and (x["w"], x["b"]) == tuple(r["sample"][0])]))
    import collections
    log("failed attempts by error:", collections.Counter(
        (x.get("err", "").split("DB::Exception:")[-1][:70]) for x in led if x["ev"] == "fail").most_common(6))
    log("refused reads by error:", collections.Counter(
        (x.get("err", "").split("DB::Exception:")[-1][:70]) for x in led if x["ev"] == "seqread_refused").most_common(4))

    # Controls. Loss: half of an acknowledged batch is deleted on a survivor.
    w, b = acked[0]
    q(alive[0], f"ALTER TABLE t.q DELETE WHERE w = {w} AND b = {b} AND id % 2 = 0", mutations_sync=1, timeout=120)
    if patiently(lost) == 0:
        sys.exit("error: the planted loss went unseen")
    # Staleness: the reader's rule, given a result with one acknowledged batch removed.
    got = {wb: QROWS for wb in acked[1:]}
    if not [wb for wb in acked if got.get(wb, 0) < QROWS]:
        sys.exit("error: the stale-read rule missed a removed batch")
    print(json.dumps({"replication.quorum_survives_one_loss": real_lost, "replication.insert_quorum": real_lost,
                      "replication.sequential_read": stale, "replication.sequential_select": stale}))


# ---------------------------------------------------------------- delete

DROWS = 60


def delete_run(subject, profile):
    """Insert a batch, delete a third of it, and read it back at once.

    Every tenth batch skips the DELETE. It is the control: its read must
    still see the rows."""
    ns = nodes(subject)
    repl = len(ns) > 1
    os.makedirs(LEDGER, exist_ok=True)
    for f in os.listdir(LEDGER):
        os.remove(os.path.join(LEDGER, f))
    eng = "ReplicatedMergeTree('/t/d', '{replica}')" if repl else "MergeTree()"
    for n in ns:
        patiently(lambda: q(n, "DROP DATABASE IF EXISTS t SYNC"))
    for n in ns:
        patiently(lambda: q(n, "CREATE DATABASE t"))
        patiently(lambda: q(n, f"CREATE TABLE t.d (id UInt64, w UInt32, b UInt32) ENGINE = {eng} ORDER BY id"))
    threads, batches = (1, 60) if profile == "conformance" else (8, 40)
    led = Ledger()
    done = threading.Event()

    def worker(w):
        rnd = random.Random(w)
        for b in range(batches):
            n = rnd.choice(ns)
            where = f"w = {w} AND b = {b}"
            data = "".join(f"{base(w,b)+i}\t{w}\t{b}\n" for i in range(DROWS)).encode()
            control = b % 10 == 9
            try:
                q(n, "INSERT INTO t.d FORMAT TSV", data=data, async_insert=0)
                if not control:
                    q(n, f"DELETE FROM t.d WHERE {where} AND id % 3 = 0", timeout=120)
                c1 = int(q(n, f"SELECT count() FROM t.d WHERE {where} AND id % 3 = 0"))
                ids = [int(x[0]) for x in rows(n, f"SELECT id FROM t.d WHERE {where} ORDER BY id")]
                c2 = sum(1 for i in ids if i % 3 == 0)
                kept = sum(1 for i in ids if i % 3 != 0)
                led.add(ev="del", w=w, b=b, node=n, control=control, visible=max(c1, c2), kept=kept)
            except Exception as e:      # noqa: BLE001
                led.add(ev="del_error", w=w, b=b, node=n, err=str(e)[:200])

    def merger():      # merges and deletes at the same time
        while not done.is_set():
            for n in ns:
                try:
                    q(n, "OPTIMIZE TABLE t.d FINAL", timeout=60)
                except Exception:       # noqa: BLE001
                    pass
            time.sleep(0.3)

    ws = [threading.Thread(target=worker, args=(w,)) for w in range(1, threads + 1)]
    m = threading.Thread(target=merger, daemon=True)
    if profile != "conformance":
        m.start()
    [t.start() for t in ws]
    [t.join() for t in ws]
    done.set()


def delete_verdict(subject, profile):
    log = lambda *a: print(*a, file=sys.stderr)       # noqa: E731
    ns = nodes(subject)
    led = read_ledger()
    dels = [r for r in led if r["ev"] == "del"]
    errors = [r for r in led if r["ev"] == "del_error"]
    real = [r for r in dels if not r["control"]]
    control = [r for r in dels if r["control"]]
    log(f"exercised: {len(real)} deletes read back, {len(control)} control batches, {len(errors)} errors")
    for r in errors[:5]:
        log("error during a delete step:", r)
    if len(real) < 20 or errors:
        sys.exit("error: too few deletes ran, or a step failed")
    if not control or any(r["visible"] != DROWS // 3 for r in control):
        sys.exit("error: a control batch, which skipped its DELETE, did not show its rows")
    visible = sum(r["visible"] for r in real)
    wrong_kept = sum(1 for r in real if r["kept"] != DROWS - DROWS // 3)
    for r in real:
        if r["visible"] or r["kept"] != DROWS - DROWS // 3:
            log("VIOLATION right after DELETE returned:", r)
            n = r["node"]
            for sql in (
                f"SELECT mutation_id, command, create_time, is_done, parts_to_do, latest_fail_reason FROM system.mutations "
                f"WHERE database = 't' AND table = 'd' AND command LIKE '%w = {r['w']} AND b = {r['b']} %'",
                f"SELECT _part, count(), countIf(id % 3 = 0) FROM t.d WHERE w = {r['w']} AND b = {r['b']} GROUP BY _part",
                f"SELECT event_time_microseconds, event_type, merge_reason, part_name, merged_from, error FROM system.part_log "
                f"WHERE database = 't' AND table = 'd' AND (part_name IN (SELECT _part FROM t.d WHERE w = {r['w']} AND b = {r['b']}) "
                f"OR has(merged_from, (SELECT any(_part) FROM t.d WHERE w = {r['w']} AND b = {r['b']}))) ORDER BY event_time_microseconds",
            ):
                try:
                    q(n, "SYSTEM FLUSH LOGS")
                    log("  evidence:", sql.split(" FROM ")[1][:30], rows(n, sql)[:8])
                except Exception as e:      # noqa: BLE001
                    log("  evidence query failed:", str(e)[:200])
    for n in ns:
        log(n, "settings:", rows(n, "SELECT name, value FROM system.settings WHERE name IN ('lightweight_delete_mode', 'lightweight_deletes_sync', 'mutations_sync', 'apply_patch_parts')"))
    # Again at the end, on every replica.
    if len(ns) > 1:
        for n in ns:
            patiently(lambda: q(n, "SYSTEM SYNC REPLICA t.d", timeout=120))
    skip = " OR ".join(f"(w = {r['w']} AND b = {r['b']})" for r in control)
    for n in ns:
        late = int(q(n, f"SELECT count() FROM t.d WHERE id % 3 = 0 AND NOT ({skip})"))
        kept = int(q(n, f"SELECT count() FROM t.d WHERE id % 3 != 0 AND NOT ({skip})"))
        if late or kept != len(real) * (DROWS - DROWS // 3):
            log(f"VIOLATION at the end on {n}: {late} deleted rows visible, {kept} kept rows of {len(real) * (DROWS - DROWS // 3)}")
        visible += late
        wrong_kept += abs(kept - len(real) * (DROWS - DROWS // 3))
    print(json.dumps({"mutate.delete_visible": visible, "mutate.delete.lightweight": visible + wrong_kept}))


if __name__ == "__main__":
    cmd, a = sys.argv[1], sys.argv[2:]
    if cmd == "setup":
        setup(a[0])
    elif cmd == "write":
        write(a[0], a[1], int(a[2]) if len(a) > 2 else 0)
    elif cmd == "stop":
        open(os.path.join(LEDGER, "stop"), "w").close()
    elif cmd == "remaining":
        print(remaining())
    elif cmd == "verdict":
        verdict(a[0], a[1])
    elif cmd == "quorum-setup":
        quorum_setup(a[0])
    elif cmd == "quorum-write":
        quorum_write(a[0], a[1], int(a[2]) if len(a) > 2 else 0)
    elif cmd == "quorum-verdict":
        quorum_verdict(a[0], a[1])
    elif cmd == "delete-run":
        delete_run(a[0], a[1])
    elif cmd == "delete-verdict":
        delete_verdict(a[0], a[1])
    else:
        sys.exit(f"unknown command {cmd}")
