"""The recording proxy, against a fake PostgreSQL server and raw protocol bytes."""
import asyncio
import base64
import struct

from compat import recorder, wire

SSL, GSSENC, CANCEL, V3 = 80877103, 80877104, 80877102, 196608


def startup() -> bytes:
    params = b"user\0postgres\0\0"
    return struct.pack("!ii", 8 + len(params), V3) + params


def query(sql: str) -> bytes:
    body = sql.encode() + b"\0"
    return b"Q" + struct.pack("!i", 4 + len(body)) + body


READY = b"Z" + struct.pack("!i", 5) + b"I"
AUTH_OK = b"R" + struct.pack("!ii", 8, 0)
VERSION = b"S" + struct.pack("!i", 4 + len(b"server_version\x0017.12\x00")) + b"server_version\x0017.12\x00"


class FakePostgres:
    """Answers a startup with AuthenticationOk, server_version and
    ReadyForQuery, and every later message with ReadyForQuery. Keeps every
    byte it receives, per connection."""

    def __init__(self):
        self.received = []

    async def start(self):
        self.server = await asyncio.start_server(self._conn, "127.0.0.1", 0)
        return self.server.sockets[0].getsockname()[:2]

    async def _conn(self, reader, writer):
        got = bytearray()
        self.received.append(got)
        try:
            head = await reader.readexactly(4)
            (n,) = struct.unpack("!i", head)
            rest = await reader.readexactly(n - 4)
            got += head + rest
            if struct.unpack("!i", rest[:4])[0] == CANCEL:
                writer.close()
                return
            writer.write(AUTH_OK + VERSION + READY)
            await writer.drain()
            while True:
                t = await reader.readexactly(1)
                (n,) = struct.unpack("!i", await reader.readexactly(4))
                body = await reader.readexactly(n - 4)
                got += t + struct.pack("!i", n) + body
                writer.write(READY)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            writer.close()


async def _setup(tmp_path):
    pg = FakePostgres()
    upstream = await pg.start()
    rec = await recorder.serve(("127.0.0.1", 0), upstream, tmp_path / "app.wire.jsonl.gz", {"app": "test"})
    return pg, rec


async def _client(rec):
    return await asyncio.open_connection("127.0.0.1", rec.port)


async def _read(reader, n):
    return await asyncio.wait_for(reader.readexactly(n), 5)


def _run(coro):
    return asyncio.run(asyncio.wait_for(coro, 20))


def test_recorder_relays_bytes_unchanged(tmp_path):
    async def go():
        pg, rec = await _setup(tmp_path)
        r, w = await _client(rec)
        w.write(startup())
        assert await _read(r, len(AUTH_OK + VERSION + READY)) == AUTH_OK + VERSION + READY
        w.write(query("SELECT 1"))
        assert await _read(r, len(READY)) == READY
        w.close()
        await rec.close()
        assert bytes(pg.received[0]) == startup() + query("SELECT 1")
    _run(go())


def test_recorder_records_both_directions_in_order(tmp_path):
    async def go():
        pg, rec = await _setup(tmp_path)
        r, w = await _client(rec)
        w.write(startup())
        await _read(r, len(AUTH_OK + VERSION + READY))
        w.write(query("SELECT 1"))
        await _read(r, len(READY))
        w.close()
        await rec.close()
        header, records = wire.read(tmp_path / "app.wire.jsonl.gz")
        assert [(x["i"], x["d"], x["t"]) for x in records] == [
            (0, "F", "startup"), (1, "B", "R"), (2, "B", "S"), (3, "B", "Z"), (4, "F", "Q"), (5, "B", "Z")]
        assert base64.b64decode(records[4]["b"]) == query("SELECT 1")
        assert header["postgres"] == "17.12"  # from the server's own server_version
    _run(go())


def test_recorder_answers_tls_requests_with_n(tmp_path):
    async def go():
        pg, rec = await _setup(tmp_path)
        r, w = await _client(rec)
        for code in (GSSENC, SSL):
            w.write(struct.pack("!ii", 8, code))
            assert await _read(r, 1) == b"N"
        w.write(startup())
        await _read(r, len(AUTH_OK + VERSION + READY))
        w.close()
        await rec.close()
        assert bytes(pg.received[0]) == startup()  # the server never sees the TLS requests
    _run(go())


def test_recorder_keeps_connections_apart(tmp_path):
    async def go():
        pg, rec = await _setup(tmp_path)
        a, b = await _client(rec), await _client(rec)
        for r, w in (a, b):
            w.write(startup())
        for r, w in (a, b):
            await _read(r, len(AUTH_OK + VERSION + READY))
        for k in range(3):
            for r, w in (b, a):
                w.write(query(f"SELECT {k}"))
                await _read(r, len(READY))
        a[1].close()
        b[1].close()
        await rec.close()
        _, records = wire.read(tmp_path / "app.wire.jsonl.gz")
        assert {x["c"] for x in records} == {0, 1}
        for c in (0, 1):
            mine = [x["i"] for x in records if x["c"] == c]
            assert mine == list(range(len(mine))) and len(mine) == 10
    _run(go())


def test_recorder_frames_split_and_batched_messages(tmp_path):
    async def session(rec, split):
        r, w = await _client(rec)
        data = startup() + query("SELECT 1") + query("SELECT 2")
        if split:
            for i in range(len(data)):
                w.write(data[i:i + 1])
                await w.drain()
        else:
            w.write(data)
        await _read(r, len(AUTH_OK + VERSION + READY) + 2 * len(READY))
        w.close()

    async def go(split):
        out = tmp_path / str(split)
        out.mkdir()
        pg, rec = await _setup(out)
        await session(rec, split)
        await rec.close()
        _, records = wire.read(out / "app.wire.jsonl.gz")
        return [(x["d"], x["t"], x["b"]) for x in records if x["d"] == "F"]

    one, many = _run(go(False)), _run(go(True))
    assert one == many and [t for _, t, _ in one] == ["startup", "Q", "Q"]


def test_recorder_survives_a_dropped_connection(tmp_path):
    async def go():
        pg, rec = await _setup(tmp_path)
        a, b = await _client(rec), await _client(rec)
        for r, w in (a, b):
            w.write(startup())
            await _read(r, len(AUTH_OK + VERSION + READY))
        a[1].write(query("SELECT 1")[:6])  # half a message, then gone
        await a[1].drain()
        a[1].transport.abort()
        b[1].write(query("SELECT 2"))
        assert await _read(b[0], len(READY)) == READY
        b[1].close()
        await rec.close()
        header, records = wire.read(tmp_path / "app.wire.jsonl.gz")
        assert header["count"] == len(records)
        assert [x["t"] for x in records if x["c"] == 1 and x["d"] == "F"] == ["startup", "Q"]
    _run(go())


def test_recorder_relays_cancel_requests(tmp_path):
    async def go():
        pg, rec = await _setup(tmp_path)
        r, w = await _client(rec)
        cancel = struct.pack("!iiii", 16, CANCEL, 42, 7)
        w.write(cancel)
        await w.drain()
        await asyncio.sleep(0.2)
        w.close()
        await rec.close()
        assert bytes(pg.received[0]) == cancel
        _, records = wire.read(tmp_path / "app.wire.jsonl.gz")
        assert [x["t"] for x in records] == ["cancel"]
    _run(go())


def test_recorder_finalizes_on_stop(tmp_path):
    async def go():
        pg, rec = await _setup(tmp_path)
        r, w = await _client(rec)
        w.write(startup())
        await _read(r, len(AUTH_OK + VERSION + READY))
        await rec.close()  # the connection is still open
        header, records = wire.read(tmp_path / "app.wire.jsonl.gz")
        assert header["count"] == len(records) == 4 and header["app"] == "test"
    _run(go())


def test_recorder_numbers_only_connections_that_speak(tmp_path):
    async def go():
        pg, rec = await _setup(tmp_path)
        r, w = await _client(rec)  # a health check: connects and leaves
        w.close()
        await asyncio.sleep(0.1)
        r, w = await _client(rec)
        w.write(startup())
        await _read(r, len(AUTH_OK + VERSION + READY))
        w.close()
        await rec.close()
        _, records = wire.read(tmp_path / "app.wire.jsonl.gz")
        assert {x["c"] for x in records} == {0}
    _run(go())
