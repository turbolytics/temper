"""What the server received: judge keeps a Trino cell's server-side query history as evidence."""
import os

from journeys.client import server_log

ROW = {"query_id": "20261223_205047_00002_69jdr", "state": "FAILED", "error_type": "USER_ERROR",
       "error_code": "SYNTAX_ERROR", "source": "pyodbc", "created": "2026-12-23 20:50:47.632 UTC",
       "query": '{"query":"SELECT 1 AS n","preparedStatements":{}}'}
OK_ROW = {"query_id": "20261223_205046_00001_69jdr", "state": "FINISHED", "error_type": None, "error_code": None,
          "source": "trino-python-client", "created": "2026-12-23 20:50:46.184 UTC", "query": "CREATE SCHEMA x"}


def test_render_lists_each_query_in_order_with_a_failed_ones_error():
    text = server_log.render([OK_ROW, ROW], lambda r: {ROW["query_id"]: "line 1:1: mismatched input '{'"}.get(r["query_id"], ""))
    assert text.index("CREATE SCHEMA x") < text.index('{"query":"SELECT 1 AS n"')
    assert "2026-12-23 20:50:47.632 UTC  FAILED  USER_ERROR SYNTAX_ERROR  (pyodbc)" in text
    assert "  error: line 1:1: mismatched input '{'" in text
    assert "2 queries" in text.splitlines()[0]


def test_render_indents_every_line_of_a_multiline_query():
    text = server_log.render([{**OK_ROW, "query": "SELECT 1\nFROM t"}], lambda r: "")
    assert "  SELECT 1\n  FROM t" in text


def test_render_cuts_a_long_query_and_a_long_error_and_says_so():
    text = server_log.render([{**ROW, "query": "x" * 5000}], lambda r: "e" * 900)
    assert "x" * server_log.QUERY_MAX in text and "x" * (server_log.QUERY_MAX + 1) not in text
    assert "e" * server_log.ERROR_MAX in text and "e" * (server_log.ERROR_MAX + 1) not in text
    assert "[1000 more characters]" in text


def test_render_stops_at_the_file_limit_and_names_what_it_left_out():
    rows = [{**OK_ROW, "query_id": f"q{i}", "query": "y" * 3000} for i in range(40)]
    text = server_log.render(rows, lambda r: "")
    assert len(text) <= server_log.FILE_MAX
    assert "queries in between not shown: the 64 KB limit" in text


def _fake_server(monkeypatch, rows, messages=None, fail=None):
    seen = {}

    class Cursor:
        def execute(self, q):
            seen["sql"] = q
            if fail:
                raise RuntimeError(fail)

        def fetchall(self):
            full = [{**r, "query_length": r.get("query_length", len(r.get("query") or ""))} for r in rows]
            return [tuple(r.get(c) for c in server_log.COLUMNS) for r in full]

    class Conn:
        def cursor(self):
            return Cursor()

        def close(self):
            seen["closed"] = True

    def connect(cp):
        seen["cp"] = cp
        return Conn()

    monkeypatch.setattr(server_log, "_connect", connect)
    def message(cp, qid):
        seen.setdefault("asked", []).append(qid)
        return (messages or {}).get(qid, "")
    monkeypatch.setattr(server_log, "_failure_message", message)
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
    monkeypatch.setattr(server_log._OPENER, "open",
                        lambda req, timeout: calls.append(req) or (_ for _ in ()).throw(OSError("x")))
    assert server_log._failure_message(CP, "../../v1/node") == ""
    assert calls == []
    assert server_log._failure_message(CP, "20261223_205047_00002_69jdr") == ""  # unreachable: no message
    assert len(calls) == 1 and calls[0].full_url == "http://trino-federated:8080/v1/query/20261223_205047_00002_69jdr"
    assert calls[0].get_header("X-trino-user") == "temper"


def test_failure_message_reads_the_servers_words_and_says_nothing_without_them(monkeypatch):
    import io

    class Reply(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    replies = iter([b'{"failureInfo": {"message": "line 1:1: mismatched input"}}', b'{"failureInfo": null}'])
    monkeypatch.setattr(server_log._OPENER, "open", lambda req, timeout: Reply(next(replies)))
    assert server_log._failure_message(CP, "q1") == "line 1:1: mismatched input"
    assert server_log._failure_message(CP, "q2") == ""


def test_the_fetch_uses_no_proxy_and_follows_no_redirect():
    import urllib.request
    assert not any(isinstance(h, urllib.request.ProxyHandler) and h.proxies for h in server_log._OPENER.handlers)
    redirects = [h for h in server_log._OPENER.handlers if isinstance(h, urllib.request.HTTPRedirectHandler)]
    assert redirects and all(h.redirect_request(None, None, 302, "", {}, "http://elsewhere/") is None
                             for h in redirects)


def test_save_leaves_out_the_readiness_checks_from_before_the_server_was_up_and_counts_them(tmp_path, monkeypatch):
    starting = {**OK_ROW, "query_id": "s1", "state": "FAILED", "error_type": "INTERNAL_ERROR",
                "error_code": "SERVER_STARTING_UP", "query": "select 1"}
    _fake_server(monkeypatch, [starting, {**starting, "query_id": "s2"}, OK_ROW, ROW])
    server_log.save(CP, str(tmp_path), secrets=[])
    text = (tmp_path / server_log.NAME).read_text()
    assert "SERVER_STARTING_UP" not in text
    assert text.splitlines()[0] == ("What the server received: 2 queries, oldest first "
                                    "(2 readiness checks from before it was up left out).")


def test_save_reads_at_most_a_bounded_prefix_of_each_query_from_the_server(tmp_path, monkeypatch):
    seen = _fake_server(monkeypatch, [OK_ROW])
    server_log.save(CP, str(tmp_path), secrets=[])
    assert f"substr(query, 1, {server_log.FETCH_MAX}) AS query" in seen["sql"]
    assert "length(query) AS query_length" in seen["sql"]


def test_a_query_cut_by_the_server_read_still_says_how_much_more_there_was(tmp_path, monkeypatch):
    _fake_server(monkeypatch, [{**OK_ROW, "query": "x" * server_log.FETCH_MAX, "query_length": 1_000_000}])
    server_log.save(CP, str(tmp_path), secrets=[])
    text = (tmp_path / server_log.NAME).read_text()
    assert f"[{1_000_000 - server_log.QUERY_MAX} more characters]" in text


def test_save_never_raises_on_text_it_cant_write(tmp_path, monkeypatch):
    _fake_server(monkeypatch, [{**OK_ROW, "query": "bad \ud800 surrogate"}])
    server_log.save(CP, str(tmp_path), secrets=[])
    assert "surrogate" in (tmp_path / server_log.NAME).read_text()


def test_secrets_are_redacted_before_anything_is_cut(tmp_path, monkeypatch):
    q = "x" * (server_log.QUERY_MAX - 3) + "hunter2"
    e = "e" * (server_log.ERROR_MAX - 3) + "hunter2"
    _fake_server(monkeypatch, [{**ROW, "query": q}], {ROW["query_id"]: e})
    server_log.save(CP, str(tmp_path), secrets=["hunter2"])
    text = (tmp_path / server_log.NAME).read_text()
    assert "hun" not in text.replace("hunter2", "")  # not even the first characters of it
    assert "***REDACTED***"[:3] in text


def test_the_couldnt_read_note_is_redacted_before_it_is_cut(tmp_path, monkeypatch):
    _fake_server(monkeypatch, [], fail="x" * 440 + "hunter2-and-more")
    server_log.save(CP, str(tmp_path), secrets=["hunter2"])
    assert "hun" not in (tmp_path / server_log.NAME).read_text().replace("***REDACTED***", "")


def test_it_asks_the_server_for_messages_only_for_queries_it_shows(tmp_path, monkeypatch):
    rows = [{**ROW, "query_id": f"q{i}", "query": "y" * 3000} for i in range(60)]
    seen = _fake_server(monkeypatch, rows)
    server_log.save(CP, str(tmp_path), secrets=[])
    assert 0 < len(seen["asked"]) < 30


def test_it_stops_asking_for_messages_when_the_time_budget_is_spent(tmp_path, monkeypatch):
    rows = [{**ROW, "query_id": f"q{i}", "query": "s"} for i in range(50)]
    seen = _fake_server(monkeypatch, rows)
    clock = iter(range(0, 10_000, 10))  # every reading of the clock is 10 s later
    monkeypatch.setattr(server_log.time, "monotonic", lambda: next(clock))
    server_log.save(CP, str(tmp_path), secrets=[])
    assert len(seen["asked"]) <= server_log.MESSAGE_BUDGET_S // 10 + 1
    assert "error messages not fetched" in (tmp_path / server_log.NAME).read_text()


def test_a_long_history_keeps_its_first_and_its_last_queries(tmp_path, monkeypatch):
    rows = [{**OK_ROW, "query_id": f"q{i}", "query": f"QUERY-{i:03d} " + "y" * 3000} for i in range(60)]
    _fake_server(monkeypatch, rows)
    server_log.save(CP, str(tmp_path), secrets=[])
    text = (tmp_path / server_log.NAME).read_text()
    assert "QUERY-000" in text and "QUERY-059" in text and "QUERY-030" not in text
    assert text.index("QUERY-000") < text.index("queries in between not shown") < text.index("QUERY-059")
    assert len(text) <= server_log.FILE_MAX
