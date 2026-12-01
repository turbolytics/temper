"""oracle record LISTEN UPSTREAM OUT APP [VERSION]

A recording proxy for capturing application traffic. It sits between an
application and a PostgreSQL server, relays every byte unchanged, and
records each message, per connection, in order (see wire.py). It changes
one thing: it answers SSLRequest and GSSENCRequest with N, so the traffic
stays readable. Every driver falls back to plain TCP.

It runs until SIGTERM, then writes OUT.
"""
import asyncio
import base64
import json
import signal
import struct
import sys
import tempfile
from pathlib import Path

from compat import wire

SSL_REQUEST, GSSENC_REQUEST, CANCEL_REQUEST = 80877103, 80877104, 80877102
FIRST = {SSL_REQUEST: "sslrequest", GSSENC_REQUEST: "gssencrequest", CANCEL_REQUEST: "cancel"}


class Recorder:
    def __init__(self, upstream: tuple, out: Path, header: dict):
        self.upstream, self.out, self.header = upstream, Path(out), dict(header)
        self.tmp = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False,
                                               dir=self.out.parent if self.out.parent.exists() else None)
        self.count = 0
        self.conns = 0
        self.tasks = set()
        self.server = None
        self.port = 0

    def record(self, c: int, i: int, d: str, t: str, msg: bytes) -> None:
        # The event loop runs one callback at a time, so lines never interleave.
        self.tmp.write(json.dumps({"c": c, "i": i, "d": d, "t": t, "b": base64.b64encode(msg).decode()}) + "\n")
        self.count += 1
        if d == "B" and t == "S" and "postgres" not in self.header:
            name, _, rest = msg[5:].partition(b"\0")
            if name == b"server_version":
                self.header["postgres"] = rest.split(b"\0", 1)[0].decode()

    async def _conn(self, reader, writer):
        task = asyncio.current_task()
        self.tasks.add(task)
        c = None  # numbered when its first message arrives, so a health check takes no number
        seq = [0]

        def rec(d, t, msg):
            nonlocal c
            if c is None:
                c = self.conns
                self.conns += 1
            self.record(c, seq[0], d, t, msg)
            seq[0] += 1

        up_writer = None
        try:
            while True:  # the untyped first messages: TLS requests, then a startup or a cancel
                head = await reader.readexactly(8)
                n, code = struct.unpack("!ii", head)
                msg = head + await reader.readexactly(n - 8)
                rec("F", FIRST.get(code, "startup"), msg)
                if code in (SSL_REQUEST, GSSENC_REQUEST):
                    writer.write(b"N")
                    await writer.drain()
                    rec("B", "N", b"N")
                    continue
                break
            up_reader, up_writer = await asyncio.open_connection(*self.upstream)
            up_writer.write(msg)
            await up_writer.drain()
            if code == CANCEL_REQUEST:
                return
            await asyncio.gather(self._pump(reader, up_writer, "F", rec),
                                 self._pump(up_reader, writer, "B", rec))
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            pass
        finally:
            for w in (writer, up_writer):
                if w is not None:
                    w.close()
            self.tasks.discard(task)

    @staticmethod
    async def _pump(src, dst, d, rec):
        """Relay src to dst as bytes arrive, and record each whole message."""
        buf = bytearray()
        try:
            while True:
                chunk = await src.read(65536)
                if not chunk:
                    break
                dst.write(chunk)
                buf += chunk
                while len(buf) >= 5:
                    (n,) = struct.unpack("!i", buf[1:5])
                    if len(buf) < 1 + n:
                        break
                    rec(d, chr(buf[0]), bytes(buf[:1 + n]))
                    del buf[:1 + n]
                await dst.drain()
        finally:
            dst.close()

    async def close(self) -> None:
        """Stop accepting, end open connections, and write the recording."""
        if self.server is not None:
            self.server.close()
        for t in list(self.tasks):
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tmp.close()
        wire.finalize(self.out, self.header, Path(self.tmp.name), self.count)
        Path(self.tmp.name).unlink()


async def serve(listen: tuple, upstream: tuple, out: Path, header: dict) -> Recorder:
    """Start a recorder listening on listen, relaying to upstream."""
    rec = Recorder(upstream, out, header)
    rec.server = await asyncio.start_server(rec._conn, *listen)
    rec.port = rec.server.sockets[0].getsockname()[1]
    return rec


def _addr(s: str) -> tuple:
    host, _, port = s.rpartition(":")
    return host, int(port)


async def _main(listen, upstream, out, header):
    rec = await serve(listen, upstream, out, header)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    print(f"recording {listen[0]}:{rec.port} -> {upstream[0]}:{upstream[1]} into {out}", flush=True)
    await stop.wait()
    await rec.close()
    print(f"wrote {rec.count} messages from {rec.conns} connections to {out}", flush=True)


def main(argv) -> int:
    if len(argv) not in (4, 5):
        print(__doc__.splitlines()[0], file=sys.stderr)
        return 2
    header = {"app": argv[3], "version": argv[4] if len(argv) == 5 else ""}
    asyncio.run(_main(_addr(argv[0]), _addr(argv[1]), Path(argv[2]), header))
    return 0
