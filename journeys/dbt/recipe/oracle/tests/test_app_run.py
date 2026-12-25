"""runner.app: a scenario's commands in a Node project, against a Supabase release."""
import json
import os

from journeys import cli_cell
from journeys.app import run as app_run
from journeys.run import read_ledger

CONNECT = {
    "via": "compose", "service": "supabase_kong_sb3_6_0",
    "hosts": {"db": "supabase_db_sb3_6_0", "pooler": "supabase_pooler_sb3_6_0", "kong": "supabase_kong_sb3_6_0"},
    "pooler_tenant": "pooler-dev",
    "keys": {"ANON_KEY": "eyJanonkey", "SERVICE_ROLE_KEY": "eyJservicekey", "PUBLISHABLE_KEY": "sb_publishable_k"},
}


def step(cmd, **kw):
    return {"phase": "run", "cmd": cmd, "quote": "q", "source": "https://supabase.com/docs/x", "read": "2026-12-14",
            **kw}


def spec_with(steps, project="demo"):
    return {"scenario": "demo", "target": "partners", "variant": "supabase-3.6.0", "reference": False,
            "settings": {}, "k": 2,
            "implementation": {"slug": "app", "runner": "app", "revision": 1, "fingerprint": "f", "source": "s",
                               "source_commit": "c", "project": project, "answer_key": "expected",
                               "steps": steps},
            "bindings": [{"role": "supabase", "component": "supabase-3-6-0", "track": "local", "version": "3.6.0",
                          "image": "kong@sha256:x", "kind": "image", "image_repository": "",
                          "connect": {"connect": CONNECT}, "secret_env": [], "host_env": ""}],
            "reference_bindings": [], "reference_settings": {}}


def project(tmp_path, expected):
    root = tmp_path / "projects"
    (root / "demo" / "expected").mkdir(parents=True)
    (root / "demo" / "node_modules").mkdir()
    for part, want in expected.items():
        (root / "demo" / "expected" / f"{part}.json").write_text(json.dumps(want))
    return str(root)


class FakeExec:
    """Each command is looked up in a script: (exit code, output, {part: observed} files to write)."""

    def __init__(self, script):
        self.script, self.calls, self.servers = script, [], []

    def __call__(self, cmd, cwd, env, timeout):
        self.calls.append((cmd, cwd, env))
        code, out, observed = self.script.get(" ".join(cmd), (0, "", {}))
        for part, value in observed.items():
            with open(os.path.join(env["TEMPER_OBSERVED"], f"{part}.json"), "w") as fh:
                json.dump(value, fh)
        return code, out

    def start(self, cmd, cwd, env, url, timeout):
        self.servers.append(["started", " ".join(cmd)])
        return "handle"

    def stop(self, handle):
        self.servers.append(["stopped", handle])


def run(tmp_path, steps, script, expected):
    fake = FakeExec(script)
    cell = app_run.app_cell(spec_with(steps), str(tmp_path / "out"), exec_step=fake,
                            projects_root=project(tmp_path, expected), servers=fake)
    return cell, fake


def test_each_part_compares_what_it_observed_with_the_expected_result(tmp_path):
    steps = [step(["node", "a.mjs"], part="a"), step(["node", "b.mjs"], part="b")]
    script = {"node a.mjs": (0, "", {"a": {"rows": [1, 2]}}), "node b.mjs": (0, "", {"b": {"rows": [3]}})}
    cell, _ = run(tmp_path, steps, script, {"a": {"rows": [1, 2]}, "b": {"rows": [4]}})
    out = cell.runs[0].outputs
    assert out["part:a"]["equal"] is True
    assert out["part:b"] == {"equal": False, "difference": "rows[0]: got 3, expected 4", "rule": None}
    assert cell.runs[0].ending == "completed"


def test_a_failing_step_stops_only_its_own_part(tmp_path):
    steps = [step(["npm", "run", "build"], part="build"), step(["node", "b.mjs"], part="b")]
    script = {"npm run build": (1, "Type error: x\nFailed to compile.\n", {}),
              "node b.mjs": (0, "", {"b": {"ok": True}})}
    cell, _ = run(tmp_path, steps, script, {"b": {"ok": True}})
    out = cell.runs[0].outputs
    assert out["part:build"]["equal"] is False and "failed" in out["part:build"]["difference"]
    assert out["part:b"]["equal"] is True
    assert "Failed to compile." in cell.runs[0].evidence[0]["tail"]


def test_a_check_that_writes_nothing_is_a_difference_not_a_crash(tmp_path):
    cell, _ = run(tmp_path, [step(["node", "a.mjs"], part="a")], {}, {"a": {"rows": []}})
    assert cell.runs[0].outputs["part:a"] == {"equal": False, "difference": "no result written", "rule": None}


def test_a_failing_step_outside_any_part_stops_the_run(tmp_path):
    steps = [step(["npm", "ci"]), step(["node", "a.mjs"], part="a")]
    cell, fake = run(tmp_path, steps, {"npm ci": (1, "boom", {})}, {"a": {}})
    assert cell.runs[0].ending == "stopped at step 1"
    assert len(fake.calls) == 1


def test_a_part_that_needs_another_is_not_run_when_that_one_differs(tmp_path):
    steps = [step(["node", "a.mjs"], part="a"), step(["node", "b.mjs"], part="b", needs="a")]
    cell, fake = run(tmp_path, steps, {"node a.mjs": (1, "no", {})}, {})
    assert cell.runs[0].outputs["part:b"]["difference"] == "not run: a didn't hold"
    assert [c[0] for c in fake.calls] == [["node", "a.mjs"]]


def test_steps_get_the_release_settings_and_may_build_their_own(tmp_path):
    steps = [step(["npx", "prisma", "migrate", "deploy"], part="m",
                  env={"DATABASE_URL": "${DATABASE_URL_TRANSACTION}?pgbouncer=true"})]
    _, fake = run(tmp_path, steps, {}, {})
    env = fake.calls[0][2]
    assert env["NEXT_PUBLIC_SUPABASE_URL"] == "http://supabase_kong_sb3_6_0:8000"
    assert env["DATABASE_URL"] == "postgresql://postgres.pooler-dev:postgres@supabase_pooler_sb3_6_0:6543/postgres" \
                                  "?pgbouncer=true"


def test_the_project_runs_in_place_and_observations_go_outside_it(tmp_path):
    _, fake = run(tmp_path, [step(["node", "a.mjs"], part="a")], {}, {})
    cmd, cwd, env = fake.calls[0]
    assert cwd == str(tmp_path / "projects" / "demo")
    assert not env["TEMPER_OBSERVED"].startswith(cwd) and not os.path.exists(env["TEMPER_OBSERVED"])


def test_a_server_runs_until_the_run_ends_even_when_a_later_step_fails(tmp_path):
    steps = [step(["npm", "start"], serve={"url": "http://127.0.0.1:3000/", "timeout_s": 60}),
             step(["node", "a.mjs"], part="a"), step(["npm", "ci"])]
    cell, fake = run(tmp_path, steps, {"npm ci": (1, "boom", {})}, {})
    assert fake.servers == [["started", "npm start"], ["stopped", "handle"]]
    assert cell.runs[0].ending == "stopped at step 3"


def test_keys_never_reach_the_ledger(tmp_path):
    steps = [step(["node", "a.mjs"], part="a")]
    script = {"node a.mjs": (1, "key eyJanonkey and eyJservicekey and sb_publishable_k", {})}
    fake = FakeExec(script)
    spec = spec_with(steps)
    out = tmp_path / "out"
    app_run.main_cell(spec, str(out), None, exec_step=fake, projects_root=project(tmp_path, {}), servers=fake)
    text = (out / "ledger.jsonl").read_text()
    assert "eyJanonkey" not in text and "eyJservicekey" not in text and "sb_publishable_k" not in text


def test_oracle_cell_runs_an_app_scenario(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(app_run, "main_cell", lambda spec, out, reference: seen.setdefault("spec", spec) and 0)
    spec_path = tmp_path / "cell.json"
    spec_path.write_text(json.dumps(spec_with([step(["node", "a.mjs"], part="a")])))
    assert cli_cell.main(["--spec", str(spec_path), "--out", str(tmp_path / "out")]) == 0
    assert seen["spec"]["implementation"]["runner"] == "app"


def test_a_ledger_row_reads_back_with_its_parts(tmp_path):
    steps = [step(["node", "a.mjs"], part="a")]
    fake = FakeExec({"node a.mjs": (0, "", {"a": {"n": 1}})})
    out = tmp_path / "out"
    app_run.main_cell(spec_with(steps), str(out), None, exec_step=fake,
                      projects_root=project(tmp_path, {"a": {"n": 1}}), servers=fake)
    cell = read_ledger(str(out / "ledger.jsonl"))
    assert cell.runs[0].outputs["part:a"]["equal"] is True and cell.subject == "supabase-3.6.0"


def test_a_failed_part_names_the_steps_error_line(tmp_path):
    out = "node:internal/modules/package_json_reader:314\n  throw new ERR_MODULE_NOT_FOUND(...)\n  ^\n" \
          "Error [ERR_MODULE_NOT_FOUND]: Cannot find package 'dotenv' imported from /projects/x/db.ts\n" \
          "    at Object.getPackageJSONURL (node:internal/modules/package_json_reader:314:9)\n" \
          "Node.js v22.24.0\n"
    cell, _ = run(tmp_path, [step(["node", "db.ts"], part="db-ts")], {"node db.ts": (1, out, {})}, {})
    assert cell.runs[0].outputs["part:db-ts"]["difference"] == (
        "expected the command to succeed, and it failed: Error [ERR_MODULE_NOT_FOUND]: Cannot find package "
        "'dotenv' imported from /projects/x/db.ts")


def test_each_step_that_ran_writes_its_whole_output_to_a_log_named_by_its_index(tmp_path):
    """logs/<subject>.<step index>.log, as a dbt cell writes them: the platform shows a log per step."""
    long_output = "\n".join(f"line {i}" for i in range(200))  # longer than the 40-line tail
    steps = [step(["node", "a.mjs"]), step(["node", "b.mjs"], part="b"), step(["node", "c.mjs"]),
             step(["node", "d.mjs"])]
    script = {"node a.mjs": (0, long_output, {}), "node b.mjs": (1, "b failed", {}), "node c.mjs": (1, "c broke", {})}
    cell, _ = run(tmp_path, steps, script, {})
    logs = tmp_path / "out" / "logs"
    assert (logs / "supabase-3.6.0.0.log").read_text() == long_output
    assert (logs / "supabase-3.6.0.1.log").read_text() == "b failed"
    assert (logs / "supabase-3.6.0.2.log").read_text() == "c broke"
    assert not (logs / "supabase-3.6.0.3.log").exists()  # never reached
    ev = cell.runs[0].evidence
    assert [ev[i]["log"] for i in (0, 1, 2)] == ["supabase-3.6.0.0.log", "supabase-3.6.0.1.log",
                                                 "supabase-3.6.0.2.log"]
    assert ev[2]["exit_code"] == 1 and ev[2]["tail"] == ["c broke"]


def test_a_steps_log_never_carries_the_release_keys(tmp_path):
    steps = [step(["node", "a.mjs"])]
    run(tmp_path, steps, {"node a.mjs": (0, "url with eyJanonkey and eyJservicekey and sb_publishable_k", {})}, {})
    text = (tmp_path / "out" / "logs" / "supabase-3.6.0.0.log").read_text()
    assert "eyJanonkey" not in text and "eyJservicekey" not in text and "sb_publishable_k" not in text


def test_a_serve_step_that_never_answered_logs_why(tmp_path):
    class NoServer(FakeExec):
        def start(self, cmd, cwd, env, url, timeout):
            raise RuntimeError("http://localhost:3000 didn't answer within 120 seconds")

    fake = NoServer({})
    steps = [step(["npm", "run", "dev"], serve={"url": "http://localhost:3000"})]
    app_run.app_cell(spec_with(steps), str(tmp_path / "out"), exec_step=fake,
                     projects_root=project(tmp_path, {}), servers=fake)
    assert "didn't answer" in (tmp_path / "out" / "logs" / "supabase-3.6.0.0.log").read_text()
