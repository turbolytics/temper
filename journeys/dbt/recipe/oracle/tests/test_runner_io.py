from journeys.runner_io import count_crashes, dbt_cmd


def test_counts_dropped_backends():
    log = (
        "Running with dbt=1.12.8\n"
        "server closed the connection unexpectedly\n"
        "server closed the connection unexpectedly\n"
        "Completed with 2 errors\n"
    )
    assert count_crashes(log) == 2


def test_counts_segfaults():
    log = "backend (pid 42) was terminated by signal 11: Segmentation fault\n"
    assert count_crashes(log) == 1


def test_clean_log_has_no_crashes():
    assert count_crashes("Completed successfully\n") == 0


def test_built_relations_reads_dbt_run_results():
    from journeys.runner_io import built_relations

    run_results = {"results": [
        {"unique_id": "model.jaffle_shop.customers", "status": "success",
         "relation_name": '"j_1"."public"."customers"'},
        {"unique_id": "seed.jaffle_shop.raw_orders", "status": "success",
         "relation_name": '"j_1"."public"."raw_orders"'},
        {"unique_id": "snapshot.jaffle_shop.orders_snapshot", "status": "success",
         "relation_name": '"j_1"."snapshots"."orders_snapshot"'},
        {"unique_id": "model.jaffle_shop.broken", "status": "error",
         "relation_name": '"j_1"."public"."broken"'},
        {"unique_id": "test.jaffle_shop.unique_customers", "status": "pass", "relation_name": None},
    ]}
    # Keyed by schema.table, without the per-run database name.
    assert built_relations(run_results) == {"public.customers", "public.raw_orders", "snapshots.orders_snapshot"}


def test_built_relations_falls_back_to_the_manifest_for_seeds():
    # dbt 1.12 writes relation_name: null for seeds; the manifest has the schema and alias.
    from journeys.runner_io import built_relations

    run_results = {"results": [{"unique_id": "seed.jaffle_shop.raw_orders", "status": "success",
                                "relation_name": None}]}
    manifest = {"nodes": {"seed.jaffle_shop.raw_orders": {"schema": "public", "alias": "raw_orders",
                                                           "name": "raw_orders"}}}
    assert built_relations(run_results, manifest) == {"public.raw_orders"}


def test_dbt_cmd_targets_the_project_profile():
    # a journey step's cmd is passed through, with the profiles dir pinned
    cmd = dbt_cmd(["dbt", "run"], profiles_dir="/p", project_dir="/j")
    assert cmd[:2] == ["dbt", "run"]
    assert "--profiles-dir" in cmd and "/p" in cmd
    assert "--project-dir" in cmd and "/j" in cmd


def test_canonical_key_names_a_model_independent_of_its_run_schema():
    from journeys.runner_io import canonical_key

    assert canonical_key("j_ab12.customers", "j_ab12") == "public.customers"
    assert canonical_key("j_ab12_elementary.dbt_models", "j_ab12") == "public_elementary.dbt_models"
    assert canonical_key("public.customers", "public") == "public.customers"
    assert canonical_key("other.t", "j_ab12") == "other.t"


def test_duckdb_profile_for_a_local_file_and_for_a_shared_service():
    import yaml
    from journeys.runner_io import profile_yaml

    local = yaml.safe_load(profile_yaml("jaffle_shop", "dbt-duckdb", path="/work/j_1.duckdb", schema="j_1", threads=4))
    out = local["jaffle_shop"]["outputs"]["subject"]
    assert (out["type"], out["path"], out["schema"], out["threads"]) == ("duckdb", "/work/j_1.duckdb", "j_1", 4)
    shared = yaml.safe_load(profile_yaml("jaffle_shop", "dbt-duckdb", path="hosted:db", schema="j_2", threads=4))
    assert shared["jaffle_shop"]["outputs"]["subject"]["path"] == "hosted:db"
    assert "token" not in profile_yaml("p", "dbt-duckdb", path="hosted:db", schema="s", threads=1)


def test_postgres_profile_is_unchanged():
    import yaml
    from journeys.runner_io import profile_yaml

    pg = yaml.safe_load(profile_yaml("jaffle_shop", "dbt-postgres", host="h", port=5433, user="u",
                                     password="", dbname="d", schema="public", threads=4))
    out = pg["jaffle_shop"]["outputs"]["subject"]
    assert (out["type"], out["host"], out["port"], out["dbname"]) == ("postgres", "h", 5433, "d")


def test_duckdb_types_map_to_the_comparison_types():
    from journeys.runner_io import duck_type

    assert duck_type("DECIMAL(16,2)") == "numeric"
    assert duck_type("DOUBLE") == "double precision"
    assert duck_type("INTEGER") == "int"
    assert duck_type("BIGINT") == "bigint"
    assert duck_type("VARCHAR") == "text"
    assert duck_type("TIMESTAMP") == "timestamp"
    assert duck_type("TIMESTAMP WITH TIME ZONE") == "timestamptz"
    assert duck_type("DATE") == "date"


def test_a_step_that_hangs_is_cut_off_and_says_so():
    from journeys.runner_io import run_with_timeout

    code, out, timed_out = run_with_timeout(["sh", "-c", "echo started; sleep 5"], timeout=0.5)
    assert timed_out and code != 0
    assert "started" in out  # the partial output is kept as evidence


def test_a_step_that_finishes_is_unchanged():
    from journeys.runner_io import run_with_timeout

    assert run_with_timeout(["sh", "-c", "echo ok; exit 3"], timeout=5) == (3, "ok\n", False)


def test_logs_never_carry_a_secret():
    from journeys.run import redact_text

    assert redact_text("connecting with S3CRET to hosted:db", ["S3CRET"]) == \
        "connecting with ***REDACTED*** to hosted:db"


def test_a_postgres_password_is_read_from_the_environment_never_written():
    import yaml
    from journeys.runner_io import profile_yaml

    text = profile_yaml("p", "dbt-postgres", threads=4, host="h", port=5432, user="u", password="",
                        password_env="HOSTED_TOKEN", dbname="db", schema="j_1", sslmode="verify-full",
                        sslrootcert="system")
    out = yaml.safe_load(text)["p"]["outputs"]["subject"]
    assert out["password"] == "{{ env_var('HOSTED_TOKEN') }}"
    assert (out["sslmode"], out["sslrootcert"]) == ("verify-full", "system")


def _io(subject):
    from journeys.runner_io import LocalRunnerIO

    return LocalRunnerIO(subject, subject, project_dir="/p", profiles_dir="/r", log_dir="/l")


def test_a_shared_postgres_database_gets_a_fresh_schema_not_a_database():
    from journeys.subjects import Subject

    s = Subject(id="hosted.pg", adapter="dbt-postgres", label="x",
                connect={"via": "hosted", "host": "h", "dbname": "db", "shared": True, "secret_env": "HOSTED_TOKEN"})
    loc = _io(s)._loc(s, "j_1")
    assert (loc["dbname"], loc["schema"], loc["shared"]) == ("db", "j_1", True)


def test_a_postgres_service_gets_a_fresh_database_per_run():
    from journeys.subjects import Subject

    s = Subject(id="pg", adapter="dbt-postgres", label="x", connect={"via": "compose", "service": "pg"})
    loc = _io(s)._loc(s, "j_1")
    assert (loc["dbname"], loc["schema"], loc["shared"]) == ("j_1", "public", False)


def test_a_shared_duckdb_service_uses_the_subjects_path():
    from journeys.subjects import Subject

    s = Subject(id="hosted", adapter="dbt-duckdb", label="x",
                connect={"via": "duckdb", "path": "hosted:db", "shared": True})
    loc = _io(s)._loc(s, "j_1")
    assert (loc["path"], loc["schema"], loc["shared"]) == ("hosted:db", "j_1", True)


def test_stop_errors_reads_dbt_error_messages_from_a_log():
    from journeys.runner_io import stop_errors
    log = "\n".join([
        "\x1b[0m13:09:55  2 of 5 ERROR creating sql view model public.stg_orders ... [\x1b[31mERROR\x1b[0m in 0.17s]",
        "\x1b[0m13:09:55    Database Error in model stg_orders (models/staging/stg_orders.sql)",
        "  Restart read required",
        "\x1b[0m13:09:55    Database Error in model stg_payments (models/staging/stg_payments.sql)",
        "  Restart read required",
        "  Database Error in model customers (models/customers.sql)",
        "  The catalog snapshot used for this transaction has been invalidated. Received from PG: 11, expected >= 13",
        "  Database Error in model orders (models/orders.sql)",
        "  [Query error (yb/tserver/service_util.h:382): The catalog snapshot used ...]",
        "  Runtime Error in model x (models/x.sql)",
        "  server closed the connection unexpectedly",
    ])
    # one entry per distinct message, in order; detail after the first sentence
    # and bracketed wrapper lines are dropped
    assert stop_errors(log) == [
        "Restart read required",
        "The catalog snapshot used for this transaction has been invalidated",
        "server closed the connection unexpectedly",
    ]


def test_stop_errors_is_empty_for_a_clean_log():
    from journeys.runner_io import stop_errors
    assert stop_errors("Done. PASS=5 WARN=0 ERROR=0 SKIP=0 TOTAL=5") == []


def test_the_crash_signal_definition_names_every_counted_marker():
    from journeys.runner_io import CRASH_MARKERS, crash_signal_definition
    text = crash_signal_definition()
    assert text.startswith("Crash signals are lines in dbt's output that say")
    for m in CRASH_MARKERS:
        assert f"“{m.pattern}”" in text
