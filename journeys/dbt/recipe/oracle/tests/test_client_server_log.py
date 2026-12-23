"""What the server received: judge keeps a Trino cell's server-side query history as evidence."""
import os

from journeys.client import server_log

ROW = {"query_id": "20261223_205047_00002_69jdr", "state": "FAILED", "error_type": "USER_ERROR",
       "error_code": "SYNTAX_ERROR", "source": "pyodbc", "created": "2026-12-23 20:50:47.632 UTC",
       "query": '{"query":"SELECT 1 AS n","preparedStatements":{}}'}
OK_ROW = {"query_id": "20261223_205046_00001_69jdr", "state": "FINISHED", "error_type": None, "error_code": None,
          "source": "trino-python-client", "created": "2026-12-23 20:50:46.184 UTC", "query": "CREATE SCHEMA x"}


def test_render_lists_each_query_in_order_with_a_failed_ones_error():
    text = server_log.render([OK_ROW, ROW], {ROW["query_id"]: "line 1:1: mismatched input '{'"})
    assert text.index("CREATE SCHEMA x") < text.index('{"query":"SELECT 1 AS n"')
    assert "2026-12-23 20:50:47.632 UTC  FAILED  USER_ERROR SYNTAX_ERROR  (pyodbc)" in text
    assert "  error: line 1:1: mismatched input '{'" in text
    assert "2 queries" in text.splitlines()[0]


def test_render_indents_every_line_of_a_multiline_query():
    text = server_log.render([{**OK_ROW, "query": "SELECT 1\nFROM t"}], {})
    assert "  SELECT 1\n  FROM t" in text


def test_render_cuts_a_long_query_and_a_long_error_and_says_so():
    text = server_log.render([{**ROW, "query": "x" * 5000}], {ROW["query_id"]: "e" * 900})
    assert "x" * server_log.QUERY_MAX in text and "x" * (server_log.QUERY_MAX + 1) not in text
    assert "e" * server_log.ERROR_MAX in text and "e" * (server_log.ERROR_MAX + 1) not in text
    assert "[1000 more characters]" in text


def test_render_stops_at_the_file_limit_and_names_what_it_left_out():
    rows = [{**OK_ROW, "query_id": f"q{i}", "query": "y" * 3000} for i in range(40)]
    text = server_log.render(rows, {})
    assert len(text) <= server_log.FILE_MAX + 200
    assert "more queries not shown: the 64 KB limit" in text


def _fake_server(monkeypatch, rows, messages=None, fail=None):
    seen = {}

    class Cursor:
        def execute(self, q):
            seen["sql"] = q
            if fail:
                raise RuntimeError(fail)

        def fetchall(self):
            return [tuple(r[c] for c in server_log.COLUMNS) for r in rows]

    class Conn:
        def cursor(self):
            return Cursor()

        def close(self):
            seen["closed"] = True

    def connect(cp):
        seen["cp"] = cp
        return Conn()

    monkeypatch.setattr(server_log, "_connect", connect)
    monkeypatch.setattr(server_log, "_failure_message",
                        lambda cp, qid: (messages or {}).get(qid, ""))
    return seen


CP = {"host": "trino-federated", "port": 8080, "user": "temper", "catalog": "lake"}


def test_save_writes_what_the_server_received_and_leaves_out_its_own_query(tmp_path, monkeypatch):
    own = {**OK_ROW, "query_id": "own", "source": server_log.SOURCE, "query": "SELECT ... system.runtime.queries"}
    seen = _fake_server(monkeypatch, [OK_ROW, ROW, own], {ROW["query_id"]: "mismatched input '{'"})
    server_log.save(CP, str(tmp_path), secrets=[])
    text = (tmp_path / server_log.NAME).read_text()
    assert "system.runtime.queries" in seen["sql"] and seen["closed"]
    assert '{"query":"SELECT 1 AS n"' in text and "mismatched input '{'" in text
    assert "SELECT ... system.runtime.queries" not in text and "2 queries" in text


def test_save_redacts_a_secret_the_queries_carry(tmp_path, monkeypatch):
    _fake_server(monkeypatch, [{**OK_ROW, "query": "CREATE CATALOG c WITH (password = 'hunter2')"}])
    server_log.save(CP, str(tmp_path), secrets=["hunter2"])
    text = (tmp_path / server_log.NAME).read_text()
    assert "hunter2" not in text and "password = '" in text


def test_save_that_cant_read_the_history_writes_why_and_never_raises(tmp_path, monkeypatch):
    _fake_server(monkeypatch, [], fail="connection refused")
    server_log.save(CP, str(tmp_path), secrets=[])
    text = (tmp_path / server_log.NAME).read_text()
    assert text.startswith("Couldn't read the server's query history: RuntimeError: connection refused")


def test_failure_message_reads_only_a_query_id_the_server_could_have_made(monkeypatch):
    calls = []
    monkeypatch.setattr(server_log.urllib.request, "urlopen", lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(OSError("x")))
    assert server_log._failure_message(CP, "../../v1/node") == ""
    assert calls == []
    assert server_log._failure_message(CP, "20261223_205047_00002_69jdr") == ""  # unreachable: no message
    assert len(calls) == 1 and calls[0][0].full_url == "http://trino-federated:8080/v1/query/20261223_205047_00002_69jdr"
    assert calls[0][0].get_header("X-trino-user") == "temper"


def test_save_leaves_out_the_readiness_checks_from_before_the_server_was_up_and_counts_them(tmp_path, monkeypatch):
    starting = {**OK_ROW, "query_id": "s1", "state": "FAILED", "error_type": "INTERNAL_ERROR",
                "error_code": "SERVER_STARTING_UP", "query": "select 1"}
    _fake_server(monkeypatch, [starting, {**starting, "query_id": "s2"}, OK_ROW, ROW])
    server_log.save(CP, str(tmp_path), secrets=[])
    text = (tmp_path / server_log.NAME).read_text()
    assert "SERVER_STARTING_UP" not in text
    assert text.splitlines()[0] == ("What the server received: 2 queries, oldest first "
                                    "(2 readiness checks from before it was up left out).")
