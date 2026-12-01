"""Wire recordings: an application's PostgreSQL traffic, message by message.

A recording is a gzipped JSON Lines file. The first line is a header: the
app, its version, the PostgreSQL version, the format version (wire) and
the record count. Every other line is one message:

    c  connection number, in accept order
    i  message number within the connection
    d  F for client to server, B for server to client
    t  the message type byte, or startup, cancel, sslrequest, gssencrequest
    b  the message's bytes, base64, type byte and length included

A later protocol replay resends the F messages and compares answers.
"""
import gzip
import json
import shutil
from pathlib import Path

WIRE_VERSION = 1


def write(path: Path, header: dict, records: list) -> None:
    """Write a recording: the header (with wire and count set), then the records."""
    header = {**header, "wire": WIRE_VERSION, "count": len(records)}
    with gzip.open(path, "wt") as f:
        for line in [header] + list(records):
            f.write(json.dumps(line) + "\n")


def finalize(path: Path, header: dict, jsonl: Path, count: int) -> None:
    """Write a recording from records already serialized one per line in
    jsonl, without loading them: the header first, then the lines as they are."""
    header = {**header, "wire": WIRE_VERSION, "count": count}
    with gzip.open(path, "wt") as out:
        out.write(json.dumps(header) + "\n")
        with open(jsonl) as f:
            shutil.copyfileobj(f, out)


def read(path: Path) -> tuple:
    """The header and the records. Refuses another format version, or a
    header whose count doesn't match the records."""
    with gzip.open(path, "rt") as f:
        header = json.loads(f.readline())
        if header.get("wire") != WIRE_VERSION:
            raise ValueError(f"{path} has wire format {header.get('wire')!r}; this reader reads version {WIRE_VERSION}")
        records = [json.loads(line) for line in f if line.strip()]
    if header.get("count") != len(records):
        raise ValueError(f"{path} header says count {header.get('count')}, and the file holds {len(records)} records")
    return header, records
