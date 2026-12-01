import gzip
import json

import pytest

from compat import wire

HEADER = {"app": "psycopg", "version": "psycopg 3.3.9", "postgres": "17.12"}
RECORDS = [{"c": 0, "i": 0, "d": "F", "t": "startup", "b": "AAAACAAEAAA="},
           {"c": 0, "i": 1, "d": "B", "t": "Z", "b": "WgAAAAVJ"}]


def _raw(path, header, records):
    with gzip.open(path, "wt") as f:
        for line in [header] + records:
            f.write(json.dumps(line) + "\n")


def test_wire_round_trips(tmp_path):
    p = tmp_path / "app.wire.jsonl.gz"
    wire.write(p, dict(HEADER), RECORDS)
    header, records = wire.read(p)
    assert header == {**HEADER, "wire": wire.WIRE_VERSION, "count": 2}
    assert records == RECORDS


def test_wire_rejects_a_wrong_count(tmp_path):
    p = tmp_path / "app.wire.jsonl.gz"
    _raw(p, {**HEADER, "wire": wire.WIRE_VERSION, "count": 5}, RECORDS * 2)
    with pytest.raises(ValueError, match="count"):
        wire.read(p)


def test_wire_rejects_another_version(tmp_path):
    p = tmp_path / "app.wire.jsonl.gz"
    _raw(p, {**HEADER, "wire": wire.WIRE_VERSION + 1, "count": 2}, RECORDS)
    with pytest.raises(ValueError, match=f"version {wire.WIRE_VERSION}"):
        wire.read(p)


def test_stamp_sets_header_fields(tmp_path):
    p = tmp_path / "app.wire.jsonl.gz"
    wire.write(p, {"app": "psycopg", "version": ""}, RECORDS)
    wire.stamp(p, version="psycopg 3.3.9")
    header, records = wire.read(p)
    assert header["version"] == "psycopg 3.3.9" and header["count"] == 2 and records == RECORDS
