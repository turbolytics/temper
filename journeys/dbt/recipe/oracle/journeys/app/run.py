"""Run one app scenario (runner.app): its commands in a Node project, against a Supabase release.

The project comes from the runner image (/projects/supabase/<project>), and runs in place:
Turbopack, next dev's bundler, refuses a node_modules that lives outside the project, so the
cell's container keeps a writable layer and each execution starts from the image's copy. Each step is an argument list. It gets the release's settings
(journeys.app.env) and TEMPER_OBSERVED, a folder where a check writes <part>.json.

A part step holds when its exit matches `expect` (succeeds by default, or fails with an error
matching `expect_error`) and, where the project commits expected/<part>.json, when what it
observed equals that. A failing part step stops only its part. A failing step outside any part
stops the run, as in a dbt journey. A `serve` step starts a server and waits for its URL; the
server runs until the run ends. Each step that ran writes its whole output to
<out>/logs/<subject>.<step index>.log, as a dbt cell does. The release's keys are redacted from
the ledger and the logs.
"""
import json
import os
import re
import shutil
import signal
import string
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from typing import Callable, Dict, List, Optional

from journeys.app.compare import compare_observed
from journeys.app.env import app_env
from journeys.run import CellResult, RunResult, _part_result, redact_text, write_ledger
from journeys.runner_io import output_tail, run_with_timeout
from journeys.verdict import NOT_REACHED, PASSED, STOPPED, journey_outcome

PROJECTS_ROOT = "/projects/supabase"
STEP_TIMEOUT = 900
REFERENCE_ENDING = "expected rows"


def _supabase(spec: dict) -> dict:
    return next(b for b in spec["bindings"] if b["kind"] == "image")


def _subject_id(binding: dict) -> str:
    return f"supabase-{binding['version']}" if binding.get("version") else binding["component"]


def _secrets(spec: dict) -> List[str]:
    return [v for v in _supabase(spec)["connect"]["connect"]["keys"].values() if v]


def _exec(cmd, cwd, env, timeout):
    code, out, timed_out = run_with_timeout(cmd, timeout, cwd=cwd, env=env)
    return code, out + (f"\n(stopped after {timeout} seconds)" if timed_out else "")


class Servers:
    """Servers a serve step starts: each in its own process group, stopped with it."""

    def start(self, cmd, cwd, env, url, timeout):
        proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                start_new_session=True)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"exited {proc.returncode} before {url} answered: " +
                                   " ".join(output_tail(proc.stdout.read(), 5)))
            try:
                urllib.request.urlopen(url, timeout=2)
                return proc
            except urllib.error.HTTPError:
                return proc  # it answered
            except OSError:
                time.sleep(0.5)
        self.stop(proc)
        raise RuntimeError(f"{url} didn't answer within {timeout} seconds")

    def stop(self, proc):
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=10)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            os.killpg(proc.pid, signal.SIGKILL)


def _step_env(base: Dict[str, str], extra: Optional[dict]) -> Dict[str, str]:
    env = dict(base)
    for k, v in (extra or {}).items():
        env[k] = string.Template(v).substitute(base)  # an unknown ${NAME} is a scenario error, raised
    return env


def error_line(text: str):
    """The line a failed step's output names its error on: the last line that says Error or error (a stack
    trace's frames and the runtime's version come after it), or else the last line. None for no output."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    named = [ln for ln in lines if re.search(r"\b\w*(Error|error|ERROR)\b", ln) and not ln.startswith("at ")]
    pick = (named or lines or [None])[-1]
    return pick[:300] if pick else None


def _write_log(log_dir: str, name: str, text: str, secrets: List[str]) -> str:
    """A step's whole output, keys redacted, as logs/<name>; returns the name."""
    os.makedirs(log_dir, exist_ok=True)
    with open(os.path.join(log_dir, name), "w") as fh:
        fh.write(redact_text(text, secrets))
    return name


def _expected(project_dir: str, part: str):
    path = os.path.join(project_dir, "expected", f"{part}.json")
    if not os.path.exists(path):
        return None, False
    with open(path) as fh:
        return json.load(fh), True


def _observed(observed_dir: str, part: str):
    path = os.path.join(observed_dir, f"{part}.json")
    if not os.path.exists(path):
        return None
    with open(path) as fh:
        return json.load(fh)


def app_cell(spec: dict, out: str, exec_step: Callable = None, projects_root: str = None,
             servers=None) -> CellResult:
    """One run of the scenario."""
    exec_step = exec_step or _exec
    servers = servers or Servers()
    projects_root = projects_root or PROJECTS_ROOT
    binding = _supabase(spec)
    impl = spec["implementation"]
    cell = CellResult(journey=spec["scenario"], subject=_subject_id(binding), reference="expected",
                      reference_ending=REFERENCE_ENDING)
    project_dir = os.path.join(projects_root, impl["project"])
    cwd = project_dir
    observed_dir = tempfile.mkdtemp(prefix="observed-")
    base = {**os.environ, **app_env(binding["connect"]["connect"]), "TEMPER_OBSERVED": observed_dir}
    outcomes: List[Optional[str]] = []
    evidence: Dict = {}
    log_dir, secrets = os.path.join(out, "logs"), _secrets(spec)
    parts: Dict[str, dict] = {}
    running = []
    stopped = False
    try:
        for idx, st in enumerate(impl["steps"]):
            if stopped:
                outcomes.append(NOT_REACHED)
                continue
            part = st.get("part")
            if part and st.get("needs") and not parts.get("part:" + st["needs"], {}).get("equal"):
                parts["part:" + part] = {"equal": False, "difference": f"not run: {st['needs']} didn't hold",
                                         "rule": None}
                outcomes.append(PASSED)
                continue
            env = _step_env(base, st.get("env"))
            if st.get("serve"):
                try:
                    running.append(servers.start(st["cmd"], cwd, env, st["serve"]["url"],
                                                 st["serve"].get("timeout_s", 120)))
                    code, text = 0, ""
                except Exception as e:  # noqa: BLE001 - a server that never answered is this step's failure
                    code, text = 1, str(e)
            else:
                code, text = exec_step(st["cmd"], cwd, env, st.get("timeout_s", STEP_TIMEOUT))
            evidence[idx] = {"log": _write_log(log_dir, f"{cell.subject}.{idx}.log", text, secrets)}
            if code != 0:
                evidence[idx].update({"exit_code": code, "tail": output_tail(text)})
            if part:
                result = _part_result(code, st.get("expect", "succeeds"), error_line(text) if code else None,
                                      st.get("expect_error"), output_tail(text))
                want, has_expected = _expected(project_dir, part)
                if result["equal"] and has_expected and code == 0:
                    result = compare_observed(_observed(observed_dir, part), want)
                parts["part:" + part] = result
                outcomes.append(PASSED)
                continue
            if code != 0:
                outcomes.append(STOPPED)
                stopped = True
            else:
                outcomes.append(PASSED)
    finally:
        for proc in running:
            servers.stop(proc)
        shutil.rmtree(observed_dir, ignore_errors=True)
    jr = journey_outcome(outcomes)
    outputs = parts if jr.ending.startswith("completed") else {}  # as a dbt run: parts of a completed run
    cell.runs.append(RunResult(step_outcomes=jr.steps, ending=jr.ending, evidence=evidence, outputs=outputs))
    return cell


def main_cell(spec: dict, out: str, reference, exec_step: Callable = None, projects_root: str = None,
              servers=None) -> int:
    """oracle cell for an app scenario: run it once and write the ledger, keys redacted."""
    os.makedirs(out, exist_ok=True)
    cell = app_cell(spec, out, exec_step=exec_step, projects_root=projects_root, servers=servers)
    write_ledger(cell, os.path.join(out, "ledger.jsonl"), redact=_secrets(spec))
    return 0
