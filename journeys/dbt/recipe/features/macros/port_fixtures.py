"""Write this feature check from dbt's own adapter test fixtures.

    python port_fixtures.py <dir of dbt-tests-adapter/src/dbt/tests/adapter/utils at COMMIT>

Each fixture whose test is dbt's `assert_equal` becomes one part: its seeds, copied
unchanged, and a model named after the macro that runs the fixture's model, unchanged,
as a subquery and keeps only the rows where a compared column differs from its
expected column, using the fixture's own null-safe `equals`, as `got` and `want`: names that
differ from the fixture's own columns, because some warehouses (ClickHouse) resolve a WHERE
clause's names to the SELECT's aliases first. One node per part, so a
fixture that fails shows its own error (an ephemeral model's failure makes dbt skip
models that don't use it). That model's expected rows are none, so a
wrong value shows as the row itself, with both values.

Fixtures checked another way (arrays, except, intersect: compared in Python by dbt's
test classes) are not ported. escape_single_quotes has a version per string-literal
dialect; Spark gets the backslash one, as in dbt-spark's own suite.
"""
import ast
import os
import re
import sys

COMMIT = "f312a3377d17926ddfccdd15d351fe3a990c3d5a"  # dbt-labs/dbt-adapters
HERE = os.path.dirname(os.path.abspath(__file__))


def load(path):
    """A fixture file's module-level string constants, read without running the file."""
    with open(path) as fh:
        tree = ast.parse(fh.read())
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) \
                and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            out[node.targets[0].id] = node.value.value
    return out


def write(rel, text):
    path = os.path.join(HERE, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text.strip() + "\n")


def main(src):
    base = load(os.path.join(src, "base_utils.py"))
    write("macros/equals.sql", base["macros__equals_sql"])
    write("macros/replace_empty.sql", base["macros__replace_empty_sql"])
    parts = []
    for name in sorted(os.listdir(src)):
        if not (name.startswith("fixture_") and name.endswith(".py")):
            continue
        macro = name[len("fixture_"):-3]
        v = load(os.path.join(src, name))
        ymls = " ".join(t for k, t in v.items() if k.startswith("models__") and k.endswith("_yml"))
        pairs = re.findall(r"- assert_equal:\s*actual:\s*(\w+)\s*expected:\s*(\w+)", ymls)
        if not pairs:
            continue
        for k, text in v.items():
            if k.startswith("seeds__") and k.endswith("_csv"):
                write(f"seeds/{k[len('seeds__'):-len('_csv')]}.csv", text)
        sql = {k: t for k, t in v.items() if k.startswith("models__") and k.endswith("_sql")}
        if macro == "escape_single_quotes":
            body = ("{% if target.type == 'spark' %}\n" + sql["models__test_escape_single_quotes_backslash_sql"].strip()
                    + "\n{% else %}\n" + sql["models__test_escape_single_quotes_quote_sql"].strip() + "\n{% endif %}")
        else:
            (body,) = sql.values()
        selects = [
            f"select '{a}' as compared, cast({a} as {{{{ dbt.type_string() }}}}) as got, "
            f"cast({e} as {{{{ dbt.type_string() }}}}) as want\nfrom (\n{body.strip()}\n) as fixture\n"
            f"where not ({{{{ equals('{a}', '{e}') }}}})"
            for a, e in pairs]
        write(f"models/{macro}.sql", f"-- dbt's {macro} fixture (dbt-tests-adapter @ {COMMIT[:7]}): rows that differ\n"
              + "\nunion all\n".join(selects))
        write(f"expected/{macro}.csv", "compared,got,want")
        parts.append(macro)
    write("expected/types.yml", "\n".join(f"{p}: {{compared: text, got: text, want: text}}" for p in parts))
    # The one class-level setting among these cases: BaseDateAdd.project_config_update types the seed.
    write("seeds/data_dateadd.yml", "version: 2\nseeds:\n  - name: data_dateadd\n    config:\n"
          "      column_types: {from_time: timestamp, result: timestamp}  # BaseDateAdd.project_config_update")
    print(" ".join(parts))


if __name__ == "__main__":
    main(sys.argv[1])
