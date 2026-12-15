"""Record how a Supabase CLI release starts the containers the matrix needs.

    python record.py 3.6.0

Runs the release's own `supabase start` once, outside any cell, then reads what it
started. For each kept container the recording holds its image (pinned by digest), its
environment, entrypoint, command, health check and network aliases, and the files the
CLI copied into it before it started. The CLI also builds the database through one-shot
jobs and SQL after Postgres starts, so the database, and each container the CLI copied
files into, becomes a derived image: the upstream image plus exactly what the CLI put
there. Those images are pushed to the worker's local registry and pinned by digest.

The project is named after the release (sb3_6_0), so each container's name
(supabase_db_sb3_6_0) is also its Compose service name and nothing is rewritten.
The keys in the recording are the CLI's published local defaults.
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Dict, List, Optional, Tuple

# The containers the matrix's rows need, in the order they start.
KEEP = ("db", "inbucket", "auth", "rest", "pooler", "kong")
# The one volume the CLI gives a kept container: the database's data, replaced by a derived image.
STATE = {"db": "/var/lib/postgresql/data"}
REGISTRY = "localhost:5000"
HERE = os.path.dirname(os.path.abspath(__file__))
RECORDINGS = os.path.join(HERE, "..", "recordings")


def project_for(version: str) -> str:
    return "sb" + version.replace(".", "_")


def service_name(container: str, project: str) -> Optional[str]:
    m = re.fullmatch(rf"/?supabase_(\w+?)_{re.escape(project)}", container)
    return m.group(1) if m else None


def _env(pairs: List[str]) -> Dict[str, str]:
    return dict(p.split("=", 1) for p in pairs or [])


def _health(hc: Optional[dict]) -> Optional[dict]:
    if not hc or not hc.get("Test"):
        return None
    out = {"test": hc["Test"]}
    for k, name in (("Interval", "interval"), ("Timeout", "timeout"), ("Retries", "retries")):
        if hc.get(k):
            out[name] = hc[k]
    return out


def recording_from_inspect(inspect: List[dict], digests: Dict[str, str], version: str, project: str) -> dict:
    """The kept containers from `docker inspect`, in start order. A bind mount, or any volume
    except a service's known state, is refused: a platform container can't mount anything."""
    by_name = {}
    for c in inspect:
        name = service_name(c["Name"], project)
        if name in KEEP:
            by_name[name] = c
    missing = [n for n in KEEP if n not in by_name]
    if missing:
        raise ValueError(f"the CLI didn't start {', '.join(missing)}")
    services = []
    for name in KEEP:
        c = by_name[name]
        cfg = c["Config"]
        state = None
        for m in c.get("Mounts") or []:
            if m.get("Type") == "volume" and STATE.get(name) == m.get("Destination"):
                state = m["Destination"]
                continue
            raise ValueError(f"{name} has a {m.get('Type')} mount at {m.get('Destination')}: platform containers "
                             "can't mount anything")
        image = digests.get(cfg["Image"]) or ""
        if "@sha256:" not in image:
            raise ValueError(f"{name}'s image {cfg['Image']} has no digest")
        aliases = sorted({a for n in c["NetworkSettings"]["Networks"].values() for a in (n.get("Aliases") or [])
                          if not re.fullmatch(r"[0-9a-f]{12}", a)})
        services.append({
            "name": name, "container": c["Name"].lstrip("/"), "image": image,
            "env": _env(cfg.get("Env")), "entrypoint": list(cfg.get("Entrypoint") or []),
            "command": list(cfg.get("Cmd") or []), "user": cfg.get("User") or "",
            "working_dir": cfg.get("WorkingDir") or "", "healthcheck": _health(cfg.get("Healthcheck")),
            "aliases": aliases, "state": state, "copied": [], "derived_image": None,
        })
    return {"cli": version, "project": project, "services": services}


def _ns(stamp: str) -> int:
    """Nanoseconds since the epoch, from Docker's RFC 3339 time or stat's '%z'."""
    s = stamp.strip().replace("T", " ").replace("Z", "")
    s = re.sub(r"\s[+-]\d{4}$", "", s)
    whole, _, frac = s.partition(".")
    secs = int(datetime.datetime.fromisoformat(whole).replace(tzinfo=datetime.timezone.utc).timestamp())
    return secs * 10**9 + int((frac or "0").ljust(9, "0")[:9])


def copied_paths(started_at: str, ctimes: Dict[str, str]) -> List[str]:
    """The files the CLI copied in: created (ctime) before the container started. A file the
    service writes itself is created after."""
    start = _ns(started_at)
    return sorted(p for p, t in ctimes.items() if _ns(t) < start)


def key_settings(plain: dict, with_provider: dict) -> List[Tuple[str, str]]:
    """Where turning on a third-party provider changes a service's environment."""
    before = {s["name"]: s["env"] for s in plain["services"]}
    out = []
    for s in with_provider["services"]:
        old = before.get(s["name"], {})
        out += [(s["name"], k) for k, v in s["env"].items() if old.get(k) != v]
    return sorted(out)


def _role(jwt: str) -> str:
    import base64
    body = jwt.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))["role"]


def keys_from_kong(kong_yml: str) -> Dict[str, str]:
    """The keys an app uses, from Kong's routing file, which maps each new-style key to the
    JWT it stands for. The anon and service role JWTs are told apart by their role claim. The
    secret key is left out: no row uses it, and the service role JWT does the same job."""
    out = {}
    for key, jwt in re.findall(r"'(sb_\w+_[\w-]+)' and '(eyJ[\w.-]+)'", kong_yml):
        role = _role(jwt)
        if role == "anon":
            out["ANON_KEY"] = jwt
            if key.startswith("sb_publishable_"):
                out["PUBLISHABLE_KEY"] = key
        elif role == "service_role":
            out["SERVICE_ROLE_KEY"] = jwt
    if set(out) != {"ANON_KEY", "PUBLISHABLE_KEY", "SERVICE_ROLE_KEY"}:
        raise ValueError(f"Kong's routing file names only {sorted(out)}")
    return out


# -- the run itself: Docker and the CLI ----------------------------------------------


def _run(cmd, **kw) -> str:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kw).stdout


def _cli(version: str, workdir: str, *args) -> str:
    return _run(["npx", "-y", f"supabase@{version}", *args], cwd=workdir)


def _configure(workdir: str, project: str, third_party: Optional[str]) -> None:
    path = os.path.join(workdir, "supabase", "config.jsonc")
    with open(path) as fh:
        s = fh.read()
    s, n1 = re.subn(r'"project_id":\s*"[^"]*"', f'"project_id": "{project}"', s, count=1)
    s, n2 = re.subn(r'("pooler":\s*\{\s*"enabled":\s*)false', r"\1true", s, count=1)
    if not (n1 and n2):
        raise RuntimeError("config.jsonc changed shape: no project_id or pooler.enabled to set")
    if third_party == "firebase":
        s, n3 = re.subn(r'("firebase":\s*\{\s*"enabled":\s*)false,\s*//\s*("project_id":\s*"[^"]*",)',
                        r"\1true, \2", s, count=1)
        if not n3:
            raise RuntimeError("config.jsonc changed shape: no firebase block to turn on")
    with open(path, "w") as fh:
        fh.write(s)


def _ctimes(container: str) -> Dict[str, str]:
    added = [l.split(" ", 1)[1] for l in _run(["docker", "diff", container]).splitlines() if l.startswith("A ")]
    added = [p for p in added if not p.startswith(("/proc", "/dev"))]
    out = _run(["docker", "exec", "-i", container, "sh", "-c",
                'while read p; do [ -f "$p" ] && stat -c "%z|%n" "$p"; done; exit 0'], input="\n".join(added) + "\n")
    return dict(reversed(l.split("|", 1)) for l in out.splitlines() if "|" in l)


def _push(ctx: str, tag: str) -> str:
    _run(["docker", "build", "-q", "-t", tag, ctx])
    _run(["docker", "push", "-q", tag])
    return json.loads(_run(["docker", "image", "inspect", "-f", "{{json .RepoDigests}}", tag]))[0]


def _derive(svc: dict, version: str, workdir: str) -> None:
    """Build the derived image: the upstream image plus the files the CLI copied in, and, for
    the database, the data directory the CLI's setup produced (read with the CLI stopped)."""
    ctx = tempfile.mkdtemp(prefix=f"derive-{svc['name']}-")
    lines = [f"FROM {svc['image']}"]
    for i, f in enumerate(svc["copied"]):
        local = os.path.join(ctx, f"copied{i}")
        _run(["docker", "cp", f"{svc['container']}:{f['path']}", local])
        with open(local, "rb") as fh:
            f["sha256"] = hashlib.sha256(fh.read()).hexdigest()
        lines.append(f"COPY copied{i} {f['path']}")
    if svc["state"]:
        lines.append(f"ADD state.tar {svc['state']}")
    svc["_dockerfile"], svc["_ctx"] = lines, ctx


def _finish_derived(svc: dict, version: str) -> None:
    ctx = svc.pop("_ctx")
    if svc["state"]:
        # The CLI is stopped, its data volume kept: read it with the image's own tar, keeping owners.
        volume = svc["container"]
        with open(os.path.join(ctx, "state.tar"), "wb") as fh:
            subprocess.run(["docker", "run", "--rm", "-v", f"{volume}:/state", "--entrypoint", "tar", svc["image"],
                            "-C", "/state", "-cf", "-", "."], check=True, stdout=fh)
    with open(os.path.join(ctx, "Dockerfile"), "w") as fh:
        fh.write("\n".join(svc.pop("_dockerfile")) + "\n")
    svc["derived_image"] = _push(ctx, f"{REGISTRY}/temper-supabase-{svc['name']}:{version}")
    shutil.rmtree(ctx)


def record_release(version: str, third_party: Optional[str] = None, derive: bool = True) -> dict:
    project = project_for(version)
    workdir = tempfile.mkdtemp(prefix=f"{project}-")
    _cli(version, workdir, "init")
    _configure(workdir, project, third_party)
    events = subprocess.Popen(["docker", "events", "--filter", "event=extract-to-dir", "--format",
                               "{{.Actor.Attributes.name}}"], stdout=subprocess.PIPE, text=True)
    try:
        _cli(version, workdir, "start")
    finally:
        events.terminate()
    copied_into = set(events.communicate()[0].split())
    try:
        return _record_started(version, project, workdir, copied_into, derive)
    except BaseException:
        _cli(version, workdir, "stop", "--no-backup")
        shutil.rmtree(workdir, ignore_errors=True)
        raise


def _record_started(version: str, project: str, workdir: str, copied_into: set, derive: bool) -> dict:
    containers = [f"supabase_{n}_{project}" for n in KEEP]
    inspect = json.loads(_run(["docker", "inspect", *containers]))
    tags = {c["Config"]["Image"] for c in inspect}
    digests = {t: json.loads(_run(["docker", "image", "inspect", "-f", "{{json .RepoDigests}}", t]))[0] for t in tags}
    rec = recording_from_inspect(inspect, digests, version, project)
    rec["keys"] = keys_from_kong(_run(["docker", "exec", f"supabase_kong_{project}", "cat", "/home/kong/kong.yml"]))
    started = {c["Name"].lstrip("/"): c["State"]["StartedAt"] for c in inspect}
    for svc in rec["services"]:
        if svc["container"] in copied_into:
            svc["copied"] = [{"path": p} for p in copied_paths(started[svc["container"]], _ctimes(svc["container"]))]
        if derive and (svc["copied"] or svc["state"]):
            _derive(svc, version, workdir)
    _cli(version, workdir, "stop")  # keeps the data volume for the database's derived image
    try:
        for svc in rec["services"]:
            if "_ctx" in svc:
                _finish_derived(svc, version)
    finally:
        for volume in _run(["docker", "volume", "ls", "-q", "--filter",
                            f"label=com.supabase.cli.project={project}"]).split():
            _run(["docker", "volume", "rm", volume])
        shutil.rmtree(workdir)
    return rec


def main(argv: List[str]) -> int:
    version = argv[0]
    os.makedirs(RECORDINGS, exist_ok=True)
    path = os.path.join(RECORDINGS, f"cli-{version}.json")
    if "--keys" in argv:  # a recording made before keys were recorded: read them from its derived Kong image
        with open(path) as fh:
            rec = json.load(fh)
        kong = next(s for s in rec["services"] if s["name"] == "kong")["derived_image"]
        rec["keys"] = keys_from_kong(_run(["docker", "run", "--rm", "--entrypoint", "cat", kong,
                                           "/home/kong/kong.yml"]))
        with open(path, "w") as fh:
            json.dump(rec, fh, indent=1, sort_keys=True)
            fh.write("\n")
        return 0
    if "--third-party-only" in argv:
        with open(path) as fh:
            rec = json.load(fh)
    else:
        rec = record_release(version)
        with open(path, "w") as fh:
            json.dump(rec, fh, indent=1, sort_keys=True)
            fh.write("\n")
    if "--third-party" in argv or "--third-party-only" in argv:
        withp = record_release(version, third_party="firebase", derive=False)
        settings = key_settings(rec, withp)
        values = {f"{svc}.{env}": next(s["env"][env] for s in withp["services"] if s["name"] == svc)
                  for svc, env in settings}
        with open(os.path.join(RECORDINGS, f"third-party-keys-{version}.json"), "w") as fh:
            json.dump({"cli": version, "provider": "firebase", "settings": settings, "values": values}, fh,
                      indent=1)
            fh.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
