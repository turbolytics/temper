"""A platform cell spec for one app scenario on one recorded release, from temper's files.

    python cell_spec.py <scenario.yml> <subject.yml>     # prints the spec as JSON

dev.sh runs a scenario with it the way the platform will: the same spec shape, the same
`oracle cell`. The platform builds its own spec from what it imported.
"""
import json
import sys

import yaml


def cell_spec(scenario: dict, subject: dict) -> dict:
    version = subject["id"].split("-", 1)[1]
    steps = [{k: v for k, v in s.items()} for s in scenario["steps"]]
    return {
        "scenario": scenario["id"], "target": "partners", "variant": subject["id"], "reference": False,
        "expected": "", "settings": {}, "k": 1,
        "implementation": {"slug": "app", "runner": "app", "revision": 1, "fingerprint": "dev",
                           "source": scenario["source"], "source_commit": scenario["commit"],
                           "project": scenario["project"], "answer_key": scenario.get("answer_key", "expected"),
                           "steps": steps},
        "bindings": [{"role": "supabase", "component": subject["component"], "track": "local", "version": version,
                      "image": "", "kind": "image", "image_repository": "",
                      "connect": {"connect": subject["connect"]}, "secret_env": [], "host_env": ""}],
        "reference_bindings": [], "reference_settings": {},
    }


if __name__ == "__main__":
    with open(sys.argv[1]) as a, open(sys.argv[2]) as b:
        print(json.dumps(cell_spec(yaml.safe_load(a), yaml.safe_load(b)), indent=1))
