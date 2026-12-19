"""python -m journeys <command> [args...]"""
import importlib
import os
import sys

COMMANDS = {
    # command: module whose main(argv) -> int runs it
    "run": "cli_run",
    "cell": "cli_cell",
    "reference": "cli_reference",
    "prepare": "cli_prepare",  # a phased client cell: ready the server, write io/in.json
    "judge": "cli_judge",      # a phased client cell: compare the toolchain's results, drop the session
    "page": "page",
    "standalone": "standalone",
    "plan": "plan",
}


def main(argv):
    # The platform's runner has a read-only filesystem and HOME on a tmpfs that nobody
    # created; dbt v2's Snowflake driver crashes without it (runner.home_exists).
    if os.environ.get("HOME"):
        os.makedirs(os.environ["HOME"], exist_ok=True)
    if not argv or argv[0] not in COMMANDS:
        print("usage: oracle {%s} ..." % ",".join(sorted(COMMANDS)), file=sys.stderr)
        return 2
    mod = importlib.import_module("journeys." + COMMANDS[argv[0]])
    return mod.main(argv[1:]) or 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
