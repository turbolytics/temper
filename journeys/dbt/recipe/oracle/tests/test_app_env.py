"""The settings a Supabase app step gets: where each service is, and the release's keys."""
from journeys.app.env import app_env

CONNECT = {
    "via": "compose", "service": "supabase_kong_sb3_6_0",
    "hosts": {"db": "supabase_db_sb3_6_0", "pooler": "supabase_pooler_sb3_6_0", "kong": "supabase_kong_sb3_6_0"},
    "pooler_tenant": "pooler-dev",
    "keys": {"ANON_KEY": "eyJanon", "SERVICE_ROLE_KEY": "eyJservice", "PUBLISHABLE_KEY": "sb_publishable_x"},
}


def test_the_api_url_and_keys_are_the_ones_the_template_reads():
    env = app_env(CONNECT)
    assert env["NEXT_PUBLIC_SUPABASE_URL"] == env["SUPABASE_URL"] == "http://supabase_kong_sb3_6_0:8000"
    assert env["NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY"] == "sb_publishable_x"
    assert (env["SUPABASE_ANON_KEY"], env["SUPABASE_SERVICE_ROLE_KEY"]) == ("eyJanon", "eyJservice")


def test_each_connection_path_points_at_its_own_host_and_port():
    env = app_env(CONNECT)
    assert env["DATABASE_URL_DIRECT"] == "postgresql://postgres:postgres@supabase_db_sb3_6_0:5432/postgres"
    assert env["DATABASE_URL_SESSION"] == \
        "postgresql://postgres.pooler-dev:postgres@supabase_pooler_sb3_6_0:5432/postgres"
    assert env["DATABASE_URL_TRANSACTION"] == \
        "postgresql://postgres.pooler-dev:postgres@supabase_pooler_sb3_6_0:6543/postgres"


def test_a_scenario_can_build_its_own_urls_from_the_parts():
    env = app_env(CONNECT)
    assert (env["SUPABASE_DB_HOST"], env["SUPABASE_POOLER_HOST"], env["SUPABASE_POOLER_TENANT"]) == \
        ("supabase_db_sb3_6_0", "supabase_pooler_sb3_6_0", "pooler-dev")
