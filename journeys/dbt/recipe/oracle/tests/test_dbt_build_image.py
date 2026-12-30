"""recipe/dbt/build-image.sh, with a fake `docker`: what it refuses, builds and prints. No image is built."""
import json
import os
import stat
import subprocess

import pytest

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "..", "dbt", "build-image.sh")
DIGEST = "sha256:" + "a" * 64
# Records its arguments, then answers as buildx does: the pushed digest, in the file --metadata-file names.
DOCKER = """#!/usr/bin/env python3
import json, os, sys
with open(os.environ["CALLS"], "a") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\\n")
print("building noise")
digest = os.environ.get("DIGEST")
with open(sys.argv[sys.argv.index("--metadata-file") + 1], "w") as fh:
    json.dump({"containerimage.digest": digest} if digest else {}, fh)
"""

pytestmark = pytest.mark.skipif(not os.path.exists(SCRIPT), reason="the recipe isn't beside the oracle (in an image)")


@pytest.fixture
def build(tmp_path):
    docker = tmp_path / "bin" / "docker"
    docker.parent.mkdir()
    docker.write_text(DOCKER)
    docker.chmod(docker.stat().st_mode | stat.S_IEXEC)
    calls = tmp_path / "calls"

    def run(*args, digest=DIGEST, **env):
        calls.write_text("")
        env = {**os.environ, "PATH": f"{docker.parent}:{os.environ['PATH']}", "CALLS": str(calls), "DIGEST": digest,
               **env}
        p = subprocess.run(["sh", SCRIPT, *args], capture_output=True, text=True, env=env)
        return p, [json.loads(line) for line in calls.read_text().splitlines()]
    return run


def after(args, flag):
    return [args[i + 1] for i, a in enumerate(args) if a == flag]


def test_it_builds_the_exact_packages_and_prints_the_pinned_image_last(build):
    p, calls = build("dbt-trino", "1.12.1", "--with", "dbt-core==1.12.8")
    assert p.returncode == 0, p.stderr
    # stdout is the pinned image alone, so a script can read it
    assert p.stdout == f"localhost:5000/temper-dbt-trino@{DIGEST}\n"
    args = calls[0]
    assert args[:2] == ["buildx", "build"] and "--push" in args
    assert after(args, "--platform") == ["linux/arm64"]
    assert set(after(args, "--build-arg")) == {"PACKAGES=dbt-core==1.12.8 dbt-trino==1.12.1", "DRIVERS="}
    assert after(args, "-t")[0].startswith("localhost:5000/temper-dbt-trino:1.12.1-")


def test_the_registry_platform_and_drivers_are_choices(build):
    p, calls = build("dbt", "2.1.0b1", "--drivers", "clickhouse,snowflake", REGISTRY="reg.example/t",
                     PLATFORM="linux/amd64")
    assert p.stdout == f"reg.example/t/temper-dbt@{DIGEST}\n"
    assert after(calls[0], "--platform") == ["linux/amd64"]
    assert "DRIVERS=clickhouse snowflake" in after(calls[0], "--build-arg")


def test_the_same_packages_in_any_order_get_the_same_tag_and_others_another(build):
    tag = lambda *a: after(build("dbt-trino", "1.12.1", *a)[1][0], "-t")[0]  # noqa: E731
    one = tag("--with", "dbt-core==1.12.8", "--with", "dbt-postgres==1.11.0")
    assert one == tag("--with", "dbt-postgres==1.11.0", "--with", "dbt-core==1.12.8")
    assert one != tag("--with", "dbt-core==1.12.7", "--with", "dbt-postgres==1.11.0")


def test_an_extra_names_a_package_too(build):
    p, calls = build("dbt-spark[pyhive]", "1.11.1", "--with", "dbt-core==1.12.8")
    assert p.stdout == f"localhost:5000/temper-dbt-spark@{DIGEST}\n"
    assert "PACKAGES=dbt-core==1.12.8 dbt-spark[pyhive]==1.11.1" in after(calls[0], "--build-arg")


@pytest.mark.parametrize("args, says", [
    (["dbt-trino", "1.12.1"], "--with dbt-core==<version>"),
    (["dbt-duckdb", "1.11.1", "--with", "dbt-core==1.12.8"], "--with duckdb==<version>"),
    (["dbt-core", "1.12.8", "--with", "dbt-duckdb==1.11.1"], "--with duckdb==<version>"),
    (["dbt-trino", "1", "--with", "dbt-core==1.12.8"], "exact version"),
    (["dbt-trino", "1.12.*", "--with", "dbt-core==1.12.8"], "exact version"),
    (["dbt-trino", "1.12.1", "--with", "dbt-core>=1.12"], "exact version"),
    (["dbt-trino", "1.12.1", "--with", "dbt-core==1.12.8; echo hi"], "exact version"),
    (["dbt-trino", "1.12.1", "--with"], "usage"),
    (["dbt-trino"], "usage"),
    (["dbt-trino", "1.12.1", "--nope", "x"], "usage"),
])
def test_what_it_refuses_builds_nothing(build, args, says):
    p, calls = build(*args)
    assert (p.returncode, p.stdout, calls) == (2, "", [])
    assert says in p.stderr


def test_a_push_that_reports_no_digest_fails(build):
    p, _ = build("dbt", "2.0.12", digest="")
    assert (p.returncode, p.stdout) == (1, "")
    assert "no digest" in p.stderr
