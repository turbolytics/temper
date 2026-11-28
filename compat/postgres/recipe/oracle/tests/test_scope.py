import pytest

from compat import scope


def write(tmp_path, body):
    d = tmp_path / "pg_duckdb"
    d.mkdir()
    (d / "scope.yml").write_text(body)
    return tmp_path


def test_every_left_out_entry_cites_the_products_docs(tmp_path):
    root = write(tmp_path, "claim: {cite: 'README.md'}\nnot_claimed:\n  - members: ['sql.command/*']\n    why: not a query\n")
    with pytest.raises(ValueError, match="cite"):
        scope.load("pg_duckdb.release", root)


def test_not_claimed_expands_whole_lists_and_single_members(tmp_path):
    root = write(tmp_path, """claim: {cite: 'README.md'}
not_claimed:
  - members: ['sql.command/*', 'sql.syntax/RETURNING']
    why: not queries
    cite: 'README.md: Execute analytics queries'
""")
    inv = {"sql.command": {"SELECT", "INSERT"}, "sql.syntax": {"RETURNING", "JOIN LEFT"}}
    assert scope.not_claimed("pg_duckdb.release", inv, root) == {"sql.command/SELECT", "sql.command/INSERT", "sql.syntax/RETURNING"}


def test_a_product_without_a_scope_file_claims_everything(tmp_path):
    assert scope.not_claimed("postgres.reference", {"sql.command": {"SELECT"}}, tmp_path) == set()


def test_pg_duckdb_scope_cites_its_readme():
    entries = scope.load("pg_duckdb.release")
    assert entries and all("README.md" in e["cite"] for e in entries)


def test_yugabyte_scope_leaves_out_only_post_15_features():
    # YugabyteDB's query layer is PostgreSQL 15.12. Its documented
    # unsupported features are in documented.yml and still count.
    entries = scope.load("yugabyte.release")
    assert entries and all("15.12" in e["why"] for e in entries)
    members = {m for e in entries for m in e["members"]}
    assert not any(m.startswith("sql.command/") for m in members)


def test_yugabyte_documented_rules_match_its_real_errors():
    # The errors yugabytedb/yugabyte:2026.1.3.1-b6 returned on 2026-11-28.
    from compat import documented
    rules = documented.load("yugabyte.release")
    cases = {
        "unsupported#exclusion constraints": ("CREATE TABLE ex(a int, EXCLUDE USING btree (a WITH =))", "EXCLUDE constraint not supported yet"),
        "unsupported#constraint triggers": ("CREATE CONSTRAINT TRIGGER ct AFTER INSERT ON pk FOR EACH ROW EXECUTE FUNCTION tf()", "CREATE CONSTRAINT TRIGGER not supported yet"),
        "unsupported#gist": ("CREATE INDEX ON g USING gist (p)", 'index method "gist" not supported yet'),
        "unsupported#listen notify": ("LISTEN foo", "LISTEN/NOTIFY is disabled"),
        "unsupported#xa syntax": ("PREPARE TRANSACTION 'x'", "PREPARE TRANSACTION not supported yet"),
        "unsupported#alter type": ("ALTER TYPE c ADD ATTRIBUTE y int", "ALTER TYPE ADD ATTRIBUTE not supported yet"),
        "unsupported#create conversion": ("CREATE CONVERSION myconv FOR 'LATIN1' TO 'UTF8' FROM iso8859_1_to_utf8", "CREATE CONVERSION not supported yet"),
        "unsupported#multi-column gin": ("CREATE INDEX ON gm USING gin (a, b)", 'access method "ybgin" does not support multicolumn indexes'),
        "unsupported#gin desc hash": ("CREATE INDEX ON gm USING gin (a DESC)", 'access method "ybgin" does not support ASC/DESC/HASH options'),
        "unsupported#create schema with elements": ("CREATE SCHEMA s1 CREATE TABLE s1t(a int)", "CREATE SCHEMA with elements not supported yet"),
        "unsupported#indexes on complex types": ("CREATE INDEX ON ix(j)", "INDEX on column of type 'JSONB' not yet supported"),
        "unsupported#trigger referencing": ("CREATE TRIGGER rt AFTER INSERT ON pk REFERENCING NEW TABLE AS nt FOR EACH STATEMENT EXECUTE FUNCTION tf()", "REFERENCING clause (transition tables) not supported yet"),
        "does not apply#index storage parameters": ("CREATE INDEX ON pk(a) WITH (fillfactor=70)", 'unrecognized parameter "fillfactor"'),
        "does not apply#transaction ids": ("SELECT xmin FROM pk", 'system column "xmin" is not supported yet'),
    }
    for rule_id, (sql, error) in cases.items():
        assert documented.match(rules, sql, {"rows": []}, {"error": error}) == rule_id, rule_id
    # ctid is not a transaction id, and the docs don't list it: it stays refused.
    assert documented.match(rules, "SELECT ctid FROM t", {"rows": []}, {"error": 'system column "ctid" is not supported yet'}) is None
