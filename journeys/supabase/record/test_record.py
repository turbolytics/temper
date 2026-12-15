"""The recording: how a Supabase CLI release starts the containers the matrix needs."""
import json
import os

import pytest

import record

HERE = os.path.dirname(__file__)
PROJECT = "sb3_6_0"
DIGESTS = {
    "public.ecr.aws/supabase/postgres:17.12.0.006":
        "public.ecr.aws/supabase/postgres@sha256:1fe65f6411963e7aee04b9bbf4dbec784879cf179e447ca54b040454bb01e6a7",
}


def load():
    with open(os.path.join(HERE, "testdata", "inspect.json")) as fh:
        return json.load(fh)


def digests_for(inspect):
    """Every image in the fixture pinned to a made-up digest, except the one real one above."""
    out = {}
    for c in inspect:
        tag = c["Config"]["Image"]
        out[tag] = DIGESTS.get(tag, tag.split(":", 1)[0] + "@sha256:" + "0" * 64)
    return out


def rec():
    inspect = load()
    return record.recording_from_inspect(inspect, digests_for(inspect), "3.6.0", PROJECT)


def test_the_project_name_is_the_release():
    assert record.project_for("3.6.0") == "sb3_6_0"


def test_only_the_kept_services_are_recorded_by_their_short_name():
    assert [s["name"] for s in rec()["services"]] == ["db", "inbucket", "auth", "rest", "pooler", "kong"]
    assert record.service_name("/supabase_pg_meta_sb3_6_0", PROJECT) == "pg_meta"


def test_every_image_is_pinned_by_digest():
    assert all("@sha256:" in s["image"] for s in rec()["services"])


def test_a_service_keeps_its_environment_command_and_health_check():
    kong = next(s for s in rec()["services"] if s["name"] == "kong")
    assert kong["container"] == "supabase_kong_sb3_6_0"
    assert kong["entrypoint"] == ["sh"] and kong["command"][0] == "-c"
    assert kong["healthcheck"]["test"] == ["CMD-SHELL", "kong health"]
    assert "KONG_DATABASE" in kong["env"]


def test_no_host_path_reaches_the_recording():
    assert "/work" not in json.dumps(rec()) and "/Users/" not in json.dumps(rec())


def test_a_bind_mount_on_a_kept_service_is_refused():
    inspect = load()
    inspect[1]["Mounts"] = [{"Type": "bind", "Source": "/Users/x/snippets", "Destination": "/snippets"}]
    with pytest.raises(ValueError, match="mount"):
        record.recording_from_inspect(inspect, digests_for(inspect), "3.6.0", PROJECT)


def test_the_database_volume_is_recorded_as_state():
    db = next(s for s in rec()["services"] if s["name"] == "db")
    assert db["state"] == "/var/lib/postgresql/data"


def test_copied_files_are_those_created_before_the_container_started():
    started = "2026-12-14T21:54:58.139869297Z"
    ctimes = {"/home/kong/kong.yml": "2026-12-14 21:54:58.082410000 +0000",
              "/usr/local/kong/nginx.conf": "2026-12-14 21:54:58.912000000 +0000"}
    assert record.copied_paths(started, ctimes) == ["/home/kong/kong.yml"]


def test_key_settings_finds_where_provider_keys_go():
    plain = {"services": [{"name": "rest", "env": {"PGRST_JWT_SECRET": "x"}},
                          {"name": "auth", "env": {"GOTRUE_JWT_SECRET": "x"}}]}
    withp = {"services": [{"name": "rest", "env": {"PGRST_JWT_SECRET": '{"keys":[]}'}},
                          {"name": "auth", "env": {"GOTRUE_JWT_SECRET": "x", "GOTRUE_NEW": "y"}}]}
    assert record.key_settings(plain, withp) == [("auth", "GOTRUE_NEW"), ("rest", "PGRST_JWT_SECRET")]


def _jwt(role):
    import base64
    body = base64.urlsafe_b64encode(json.dumps({"role": role}).encode()).decode().rstrip("=")
    return f"eyJhbGciOiJIUzI1NiJ9.{body}.sig"


def test_keys_come_from_kongs_routing_file_and_the_secret_key_is_left_out():
    kong = (f"- \"apikey:$((query_params.apikey == 'sb_secret_abc' and '{_jwt('service_role')}') or "
            f"(query_params.apikey == 'sb_publishable_xyz' and '{_jwt('anon')}') or query_params.apikey)\"")
    assert record.keys_from_kong(kong) == {"PUBLISHABLE_KEY": "sb_publishable_xyz", "ANON_KEY": _jwt("anon"),
                                           "SERVICE_ROLE_KEY": _jwt("service_role")}
