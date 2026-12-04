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
