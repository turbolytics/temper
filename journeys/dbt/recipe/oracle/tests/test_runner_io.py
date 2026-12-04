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


def test_dbt_cmd_targets_the_project_profile():
    # a journey step's cmd is passed through, with the profiles dir pinned
    cmd = dbt_cmd(["dbt", "run"], profiles_dir="/p", project_dir="/j")
    assert cmd[:2] == ["dbt", "run"]
    assert "--profiles-dir" in cmd and "/p" in cmd
    assert "--project-dir" in cmd and "/j" in cmd
