"""Compose services from a recording: what the platform starts for one Supabase release."""
import json
import os

import pytest

import compose

HERE = os.path.dirname(__file__)
REC = os.path.join(HERE, "..", "recordings")
OURS = {"keys": [{"kty": "RSA", "kid": "temper-test", "alg": "RS256", "use": "sig", "n": "abc", "e": "AQAB"}]}


def load(name):
    with open(os.path.join(REC, name)) as fh:
        return json.load(fh)


def services():
    return compose.compose_services(load("cli-3.6.0.json"), load("third-party-keys-3.6.0.json"), OURS)


def test_each_service_is_named_as_the_cli_names_its_container():
    assert sorted(services()) == sorted(f"supabase_{n}_sb3_6_0" for n in
                                        ("db", "inbucket", "auth", "rest", "pooler", "kong"))


def test_no_service_mounts_anything():
    assert not any(k in s for s in services().values() for k in ("volumes", "tmpfs"))


def test_every_image_is_pinned_and_derived_where_the_cli_put_files_or_state():
    svcs = services()
    assert all("@sha256:" in s["image"] for s in svcs.values())
    for n in ("db", "kong", "pooler"):
        assert svcs[f"supabase_{n}_sb3_6_0"]["image"].startswith("localhost:5000/temper-supabase-")


def test_kong_depends_on_everything_else_in_start_order():
    deps = services()["supabase_kong_sb3_6_0"]["depends_on"]
    assert deps == [f"supabase_{n}_sb3_6_0" for n in ("db", "inbucket", "auth", "rest", "pooler")]


def test_every_service_has_a_health_check_in_compose_form():
    for name, s in services().items():
        hc = s.get("healthcheck")
        if name.startswith("supabase_rest_"):  # the CLI gives PostgREST none: it is ready when the API answers
            assert hc is None
            continue
        assert hc["test"][0] in ("CMD", "CMD-SHELL") and hc["interval"].endswith("s")


def test_our_key_goes_first_where_the_cli_puts_provider_keys_and_supabase_keys_stay():
    plain = json.loads(next(s for s in load("cli-3.6.0.json")["services"] if s["name"] == "rest")
                       ["env"]["PGRST_JWT_SECRET"])
    keys = json.loads(services()["supabase_rest_sb3_6_0"]["environment"]["PGRST_JWT_SECRET"])["keys"]
    assert keys[0]["kid"] == "temper-test" and keys[1:] == plain["keys"]


def test_state_without_a_derived_image_is_refused():
    rec = load("cli-3.6.0.json")
    next(s for s in rec["services"] if s["name"] == "db")["derived_image"] = None
    with pytest.raises(ValueError, match="db"):
        compose.compose_services(rec, None, OURS)


def test_durations_become_compose_strings():
    assert compose.duration(2_000_000_000) == "2s" and compose.duration(500_000_000) == "500ms"


def test_dollar_signs_are_escaped_for_compose_and_come_back_unchanged():
    raw = next(s for s in load("cli-3.6.0.json")["services"] if s["name"] == "kong")["command"]
    kong = services()["supabase_kong_sb3_6_0"]
    assert "$$(ulimit -Hn)" in kong["command"][1]
    assert compose.unescape(kong["command"]) == raw


def test_each_release_gets_a_subject_naming_its_hosts_and_keys():
    rec = load("cli-3.6.0.json")
    s = compose.subject_for(rec)
    assert (s["id"], s["component"]) == ("supabase-3.6.0", "supabase-3-6-0")
    assert s["connect"]["service"] == "supabase_kong_sb3_6_0"
    assert s["connect"]["hosts"] == {"db": "supabase_db_sb3_6_0", "pooler": "supabase_pooler_sb3_6_0",
                                     "kong": "supabase_kong_sb3_6_0"}
    assert s["connect"]["keys"] == rec["keys"] and s["connect"]["pooler_tenant"] == "pooler-dev"


def test_the_network_is_internal_as_a_platform_cells_is():
    doc = compose.compose_document(services())
    assert doc["networks"] == {"default": {"internal": True}}
    assert sorted(doc["services"]) == sorted(services())


def test_each_service_keeps_its_recorded_aliases():
    svcs = services()
    assert svcs["supabase_db_sb3_6_0"]["networks"] == {"default": {"aliases": ["db", "db-sb3-6-0", "db.supabase.internal"]}}
    assert svcs["supabase_kong_sb3_6_0"]["networks"]["default"]["aliases"] == ["api.supabase.internal", "kong"]
