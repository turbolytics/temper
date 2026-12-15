"""Compose services from each recording: what the platform starts for a Supabase release.

    python compose.py      # writes ../compose.yml from every ../recordings/cli-*.json

Each service is named as the CLI names its container, runs the derived image where the
CLI put files or state into it, and mounts nothing. Kong is the component the platform
starts last: its depends_on lists every other service in start order, because the
platform's importer reads only the component's own depends_on.

The third-party auth row signs tokens with our test key. It goes where the CLI puts a
provider's keys when the provider is turned on (recordings/third-party-keys-<version>.json),
first, ahead of Supabase's own keys, as the CLI does.
"""
import glob
import json
import os
import sys
from typing import Dict, Optional

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
COMPONENT = "kong"
TEST_JWKS = os.path.join(ROOT, "keys", "test-jwks.json")


def duration(ns: int) -> str:
    return f"{ns // 1_000_000_000}s" if ns % 1_000_000_000 == 0 else f"{ns // 1_000_000}ms"


def _health(hc: Optional[dict]) -> Optional[dict]:
    if not hc:
        return None
    out = {"test": hc["test"]}
    for k in ("interval", "timeout"):
        if hc.get(k):
            out[k] = duration(hc[k])
    if hc.get("retries"):
        out["retries"] = hc["retries"]
    return out


def compose_services(rec: dict, third_party: Optional[dict], jwks: dict) -> Dict[str, dict]:
    by_name = {s["name"]: s for s in rec["services"]}
    order = [s["name"] for s in rec["services"]]
    keyed = {tuple(x) for x in (third_party or {}).get("settings", [])}
    out = {}
    for name in order:
        s = by_name[name]
        if (s["state"] or s["copied"]) and not s["derived_image"]:
            raise ValueError(f"{name} needs a derived image: the CLI put files or state into it")
        env = dict(s["env"])
        for svc, var in keyed:
            if svc == name:
                env[var] = json.dumps({"keys": jwks["keys"] + json.loads(env[var])["keys"]}, separators=(",", ":"))
        svc_def = {"image": s["derived_image"] or s["image"], "environment": env}
        if s["entrypoint"]:
            svc_def["entrypoint"] = s["entrypoint"]
        if s["command"]:
            svc_def["command"] = s["command"]
        if s["user"]:
            svc_def["user"] = s["user"]
        if s["working_dir"]:
            svc_def["working_dir"] = s["working_dir"]
        if s.get("aliases"):  # the CLI's network gives each service short names too (db, kong, ...)
            svc_def["networks"] = {"default": {"aliases": list(s["aliases"])}}
        hc = _health(s["healthcheck"])
        if hc:
            svc_def["healthcheck"] = hc
        if name == COMPONENT:
            svc_def["depends_on"] = [by_name[n]["container"] for n in order if n != COMPONENT]
        for k in ("environment", "entrypoint", "command", "healthcheck"):
            if k in svc_def:
                svc_def[k] = escape(svc_def[k])
        out[s["container"]] = svc_def
    return out


def escape(v):
    """Compose substitutes $NAME, so a literal $ is written $$."""
    if isinstance(v, str):
        return v.replace("$", "$$")
    if isinstance(v, list):
        return [escape(x) for x in v]
    if isinstance(v, dict):
        return {k: escape(x) for k, x in v.items()}
    return v


def unescape(v):
    """What Compose, and the platform's importer, read back: $$ is a literal $."""
    if isinstance(v, str):
        return v.replace("$$", "$")
    if isinstance(v, list):
        return [unescape(x) for x in v]
    if isinstance(v, dict):
        return {k: unescape(x) for k, x in v.items()}
    return v


# The pooler's tenant, as the CLI writes it into /app/pooler_tenant.exs ("external_id").
POOLER_TENANT = "pooler-dev"


def subject_for(rec: dict) -> dict:
    """The release as the runner and the platform's importer see it: the API's component
    service, where each service the app steps reach is, and the release's keys."""
    by_name = {s["name"]: s["container"] for s in rec["services"]}
    version = rec["cli"]
    return {
        "id": f"supabase-{version}", "component": "supabase-" + version.replace(".", "-"),
        "label": f"Supabase CLI {version} (local)",
        "connect": {"via": "compose", "service": by_name[COMPONENT],
                    "hosts": {n: by_name[n] for n in ("db", "pooler", "kong")},
                    "pooler_tenant": POOLER_TENANT, "keys": rec["keys"]},
    }


def compose_document(services: Dict[str, dict]) -> dict:
    """compose.yml: the services, on an internal network with no route out, as a platform cell's is.
    A local run that needed the internet would otherwise pass here and fail on the platform."""
    return {"services": services, "networks": {"default": {"internal": True}}}


def main() -> int:
    with open(TEST_JWKS) as fh:
        jwks = json.load(fh)
    services = {}
    for path in sorted(glob.glob(os.path.join(ROOT, "recordings", "cli-*.json"))):
        with open(path) as fh:
            rec = json.load(fh)
        tp_path = os.path.join(ROOT, "recordings", f"third-party-keys-{rec['cli']}.json")
        with open(tp_path) as fh:
            third_party = json.load(fh)
        services.update(compose_services(rec, third_party, jwks))
        subject = subject_for(rec)
        os.makedirs(os.path.join(ROOT, "subjects"), exist_ok=True)
        with open(os.path.join(ROOT, "subjects", f"{subject['id']}.yml"), "w") as fh:
            fh.write(f"# Generated by record/compose.py from recordings/cli-{rec['cli']}.json. Do not edit.\n")
            yaml.safe_dump(subject, fh, sort_keys=False, width=120)
    header = ("# Generated by record/compose.py from recordings/. Do not edit: record a release and run it again.\n"
              "# The keys here are the Supabase CLI's published local defaults, and our test key's public half.\n")
    with open(os.path.join(ROOT, "compose.yml"), "w") as fh:
        fh.write(header)
        yaml.safe_dump(compose_document(services), fh, sort_keys=False, width=120)
    return 0


if __name__ == "__main__":
    sys.exit(main())
