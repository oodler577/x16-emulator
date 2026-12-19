#!/usr/bin/env python3
"""
nettestd - debug / test server for the libnet_uci socket library.

Runs on the host and talks to the C64 test client (demo/nettest.p8).
Standard library only.  Every connection starts in line mode: the client
sends one ASCII command line ending in LF, and the server answers with a
line.  Some commands then switch the connection into a raw data mode.

TCP commands (port PORT, default 6464):

  PING                  -> "PONG"                         (stays in line mode)
  LOG <text>            -> nothing, prints "[c64] text"   (stays in line mode)
  RESULT <text>         -> nothing, prints and records it (stays in line mode)
  DONE <pass> <fail>    -> "BYE", prints a summary, closes
  SOAKTIME              -> "OK SOAKTIME <minutes>" (--soak-minutes, for demo/soak.p8);
                           the connection then has no idle timeout (it is the soak
                           test's log connection)
  ECHO                  -> "OK ECHO", then echoes raw bytes until the client closes
  SOURCE <n> [ms]       -> "OK SOURCE <n>", sends n pattern bytes, then closes.
                           With ms, pauses ms milliseconds between 256 byte pieces.
  SINK <n>              -> "OK SINK <n>", reads n pattern bytes, checks them, then
                           sends "RESULT PASS|FAIL <got> <errors> <first_bad> <ms>"
                           and waits for the client to close.
  CLOSE                 -> "OK CLOSE", then closes at once (EOF test)
  HOLD <ms>             -> "OK HOLD", sends nothing for ms, then "BYE" and closes
  RESET                 -> "OK RESET", then closes with an RST (SO_LINGER 0) instead of a FIN
  STALL <n> <ms>        -> "OK STALL", sends n pattern bytes, then nothing for ms
                           (connection open), then closes
  RESETAFTER <n>        -> "OK RESETAFTER", sends n pattern bytes, then an RST
  SINKRESET <n>         -> "OK SINKRESET", reads n bytes, then an RST (client still sending)
  LONGLINE <n>          -> "OK LONGLINE", a line of n "A"s, then "SHORT", then closes
  HALFCLOSE             -> "OK HALFCLOSE", then closes its sending side only (FIN) and
                           counts the pattern bytes it still receives until the client
                           closes
  HALFRESULT            -> "OK HALFRESULT <bytes> <errors>" of the last HALFCLOSE
  CONNECTBACK <port>    -> "OK CONNECTBACK", then connects to the client's address
                           on <port>, sends "HELLO FROM SERVER\\n" and echoes.

UDP (same port number): every datagram is echoed back to its sender, except
datagrams that start with "U:", which are commands (ASCII, fields separated
by spaces; nothing is echoed):

  U:SEND <count> <size> [ms]  -> count datagrams of size bytes; datagram i holds
                                 pattern bytes starting at stream offset i, so its
                                 first byte is i % 251.  ms pause between them.
  U:WHO                       -> "PORT <p>": the source port the datagram came from
  U:OTHER <size>              -> a size byte datagram starting "WRONGPORT" sent from
                                 a different local port, then 300 ms later one
                                 starting "RIGHTPORT" from the normal port
  U:TO <port> <size> [ms]     -> after ms (default 300) a size byte pattern datagram
                                 from the normal port to the sender's address on <port>

Pattern bytes: byte k of a stream is k % 251.  The prime modulus makes a
dropped, doubled or shifted byte show up even across 256 byte boundaries.
"""

import argparse
import asyncio
import datetime
import socket
import struct
import sys
import time

PATTERN_MOD = 251
LINE_MAX = 200


def pattern(offset: int, length: int) -> bytes:
    """Pattern bytes [offset, offset+length)."""
    start = offset % PATTERN_MOD
    block = bytes(range(PATTERN_MOD))
    out = bytearray()
    out += block[start:]
    while len(out) < length:
        out += block
    return bytes(out[:length])


def ts() -> str:
    return datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]


class Server:
    def __init__(self, args):
        self.args = args
        self.conn_id = 0
        self.results = []
        self.done_event = asyncio.Event()
        self.done_summary = None
        self.open_now = 0
        self.open_max = 0
        self.no_idle = set()        # connection ids without an idle timeout
        self.half_result = (0, 0)   # HALFCLOSE: bytes received, bad bytes

    def log(self, cid, msg):
        print(f"{ts()} [{cid:>3}] {msg}", flush=True)

    def dump(self, cid, label, data: bytes):
        if not self.args.verbose:
            return
        for i in range(0, min(len(data), 256), 16):
            chunk = data[i:i + 16]
            hexs = " ".join(f"{b:02x}" for b in chunk)
            text = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
            self.log(cid, f"  {label} {i:04x}: {hexs:<47}  {text}")
        if len(data) > 256:
            self.log(cid, f"  {label} ... ({len(data)} bytes total)")

    # ------------------------------------------------------------------ TCP

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.conn_id += 1
        cid = self.conn_id
        peer = writer.get_extra_info("peername")
        self.log(cid, f"connect from {peer[0]}:{peer[1]}")
        self.open_now += 1
        self.open_max = max(self.open_max, self.open_now)
        try:
            await self.line_mode(cid, reader, writer, peer)
        except (ConnectionResetError, BrokenPipeError) as e:
            self.log(cid, f"connection error: {e!r}")
        except asyncio.IncompleteReadError:
            self.log(cid, "client closed mid-transfer")
        except asyncio.TimeoutError:
            self.log(cid, "timeout, closing")
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass
            self.open_now -= 1
            self.no_idle.discard(cid)
            self.log(cid, "closed")

    async def readline(self, reader, idle=None):
        """Read a line ending in LF (CR ignored).  None on EOF."""
        buf = bytearray()
        while True:
            b = await asyncio.wait_for(reader.read(1), timeout=idle)
            if not b:
                return None if not buf else buf.decode("latin-1")
            if b == b"\n":
                return buf.decode("latin-1").rstrip("\r")
            buf += b
            if len(buf) > LINE_MAX:
                return buf.decode("latin-1")

    async def send_line(self, cid, writer, text):
        self.log(cid, f"-> {text}")
        writer.write(text.encode("latin-1") + b"\n")
        await writer.drain()

    async def line_mode(self, cid, reader, writer, peer):
        while True:
            line = await self.readline(reader, None if cid in self.no_idle else self.args.idle)
            if line is None:
                self.log(cid, "EOF in line mode")
                return
            parts = line.split()
            if not parts:
                continue
            cmd = parts[0].upper()
            if cmd not in ("LOG", "RESULT"):
                self.log(cid, f"<- {line}")

            if cmd == "PING":
                await self.send_line(cid, writer, "PONG")
            elif cmd == "SOAKTIME":
                self.no_idle.add(cid)
                await self.send_line(cid, writer, f"OK SOAKTIME {self.args.soak_minutes}")
            elif cmd == "LOG":
                print(f"{ts()} [c64] {line[4:]}", flush=True)
            elif cmd == "RESULT":
                text = line[7:]
                self.results.append(text)
                print(f"{ts()} [c64] RESULT {text}", flush=True)
            elif cmd == "DONE":
                self.done_summary = " ".join(parts[1:])
                await self.send_line(cid, writer, "BYE")
                self.print_summary()
                self.done_event.set()
                return
            elif cmd == "ECHO":
                await self.send_line(cid, writer, "OK ECHO")
                await self.echo(cid, reader, writer)
                return
            elif cmd == "SOURCE":
                n = int(parts[1]) if len(parts) > 1 else 1024
                pause = int(parts[2]) if len(parts) > 2 else 0
                await self.send_line(cid, writer, f"OK SOURCE {n}")
                await self.source(cid, writer, n, pause)
                return
            elif cmd == "SINK":
                n = int(parts[1]) if len(parts) > 1 else 1024
                await self.send_line(cid, writer, f"OK SINK {n}")
                await self.sink(cid, reader, writer, n)
                return
            elif cmd == "CLOSE":
                await self.send_line(cid, writer, "OK CLOSE")
                return
            elif cmd == "HOLD":
                ms = int(parts[1]) if len(parts) > 1 else 2000
                await self.send_line(cid, writer, "OK HOLD")
                await asyncio.sleep(ms / 1000)
                await self.send_line(cid, writer, "BYE")
                return
            elif cmd == "RESET":
                await self.send_line(cid, writer, "OK RESET")
                await asyncio.sleep(0.2)
                self.abort(cid, writer)
                return
            elif cmd == "STALL":
                n = int(parts[1]) if len(parts) > 1 else 1500
                ms = int(parts[2]) if len(parts) > 2 else 5000
                await self.send_line(cid, writer, "OK STALL")
                await self.source(cid, writer, n, 0)
                await asyncio.sleep(ms / 1000)
                self.log(cid, "stall over, closing")
                return
            elif cmd == "RESETAFTER":
                n = int(parts[1]) if len(parts) > 1 else 4000
                await self.send_line(cid, writer, "OK RESETAFTER")
                await self.source(cid, writer, n, 0)
                await asyncio.sleep(0.3)
                self.abort(cid, writer)
                return
            elif cmd == "SINKRESET":
                n = int(parts[1]) if len(parts) > 1 else 2000
                await self.send_line(cid, writer, "OK SINKRESET")
                got = 0
                while got < n:
                    data = await asyncio.wait_for(reader.read(n - got), timeout=self.args.idle)
                    if not data:
                        break
                    got += len(data)
                self.log(cid, f"sinkreset: read {got} bytes")
                self.abort(cid, writer)
                return
            elif cmd == "LONGLINE":
                n = int(parts[1]) if len(parts) > 1 else 300
                await self.send_line(cid, writer, "OK LONGLINE")
                writer.write(b"A" * n + b"\n" + b"SHORT\n")
                await writer.drain()
                return
            elif cmd == "HALFCLOSE":
                await self.send_line(cid, writer, "OK HALFCLOSE")
                writer.write_eof()
                got = errors = 0
                while True:
                    data = await asyncio.wait_for(reader.read(4096), timeout=self.args.idle)
                    if not data:
                        break
                    errors += sum(a != b for a, b in zip(data, pattern(got, len(data))))
                    got += len(data)
                self.half_result = (got, errors)
                self.log(cid, f"halfclose: received {got} bytes after our FIN, {errors} bad")
                return
            elif cmd == "HALFRESULT":
                await self.send_line(cid, writer, f"OK HALFRESULT {self.half_result[0]} {self.half_result[1]}")
            elif cmd == "CONNECTBACK":
                port = int(parts[1])
                await self.send_line(cid, writer, "OK CONNECTBACK")
                asyncio.create_task(self.connect_back(cid, peer[0], port))
            else:
                await self.send_line(cid, writer, f"ERR unknown command {cmd}")

    def abort(self, cid, writer):
        """Close with an RST (SO_LINGER 0) instead of a FIN."""
        sock = writer.get_extra_info("socket")
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        self.log(cid, "closing with RST")
        writer.transport.abort()

    async def echo(self, cid, reader, writer):
        total = 0
        t0 = time.monotonic()
        while True:
            data = await asyncio.wait_for(reader.read(4096), timeout=self.args.idle)
            if not data:
                break
            self.dump(cid, "echo", data)
            total += len(data)
            writer.write(data)
            await writer.drain()
        dt = time.monotonic() - t0
        self.log(cid, f"echo done: {total} bytes in {dt:.2f}s")

    async def source(self, cid, writer, n, pause_ms):
        t0 = time.monotonic()
        piece = 256 if pause_ms else 4096
        sent = 0
        while sent < n:
            k = min(piece, n - sent)
            writer.write(pattern(sent, k))
            await writer.drain()
            sent += k
            if pause_ms:
                await asyncio.sleep(pause_ms / 1000)
        # make sure everything left the socket before the FIN
        await writer.drain()
        dt = time.monotonic() - t0
        self.log(cid, f"source done: {sent} bytes queued in {dt:.2f}s")

    async def sink(self, cid, reader, writer, n):
        got = 0
        errors = 0
        first_bad = -1
        t0 = time.monotonic()       # from the OK line, so C64 side time counts
        while got < n:
            data = await asyncio.wait_for(reader.read(min(4096, n - got)), timeout=self.args.idle)
            if not data:
                self.log(cid, f"sink: client closed after {got} of {n} bytes")
                break
            expect = pattern(got, len(data))
            if data != expect:
                for i, (a, b) in enumerate(zip(data, expect)):
                    if a != b:
                        errors += 1
                        if first_bad < 0:
                            first_bad = got + i
                            self.log(cid, f"sink: first bad byte at {first_bad}: got {a:02x} expected {b:02x}")
                            self.dump(cid, "bad", data[max(0, i - 16):i + 32])
            got += len(data)
        ms = int((time.monotonic() - t0) * 1000)
        ok = got == n and errors == 0
        rate = (got / 1024) / (ms / 1000) if ms else 0
        self.log(cid, f"sink: {got}/{n} bytes, {errors} errors, {ms} ms, {rate:.2f} KiB/s")
        await self.send_line(cid, writer, f"RESULT {'PASS' if ok else 'FAIL'} {got} {errors} {first_bad} {ms}")
        # let the client read the result and close first
        try:
            while await asyncio.wait_for(reader.read(256), timeout=self.args.idle):
                pass
        except asyncio.TimeoutError:
            pass

    async def connect_back(self, cid, host, port):
        await asyncio.sleep(0.5)
        self.log(cid, f"connect back to {host}:{port}")
        try:
            r, w = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=10)
        except Exception as e:
            self.log(cid, f"connect back failed: {e!r}")
            return
        await self.send_line(cid, w, "HELLO FROM SERVER")
        try:
            await self.echo(cid, r, w)
        except Exception as e:
            self.log(cid, f"connect back echo ended: {e!r}")
        w.close()

    def print_summary(self):
        print("=" * 60, flush=True)
        print(f"test run finished: {self.done_summary}", flush=True)
        print(f"server: {self.conn_id} connections, at most {self.open_max} open at once, "
              f"{self.open_now} open now", flush=True)
        for r in self.results:
            print(f"  {r}", flush=True)
        print("=" * 60, flush=True)


class UdpEcho(asyncio.DatagramProtocol):
    def __init__(self, server: Server):
        self.server = server

    def connection_made(self, transport):
        self.transport = transport

    def log(self, msg):
        self.server.log(0, "udp " + msg)

    def datagram_received(self, data, addr):
        if data.startswith(b"U:"):
            text = data[2:].decode("latin-1", "replace").strip("\x00\r\n ")
            self.log(f"<- {text!r} from {addr[0]}:{addr[1]}")
            try:
                self.command(text.split(), addr)
            except (ValueError, IndexError) as e:
                self.log(f"bad command: {e!r}")
                self.transport.sendto(b"ERR " + text.encode("latin-1"), addr)
            return
        self.log(f"{len(data)} bytes from {addr[0]}:{addr[1]}, echoing")
        self.server.dump(0, "udp", data)
        self.transport.sendto(data, addr)

    def command(self, parts, addr):
        cmd = parts[0].upper()
        if cmd == "SEND":
            count, size = int(parts[1]), int(parts[2])
            gap = int(parts[3]) if len(parts) > 3 else 0
            asyncio.ensure_future(self.send_burst(addr, count, size, gap))
        elif cmd == "WHO":
            self.transport.sendto(f"PORT {addr[1]}".encode(), addr)
        elif cmd == "OTHER":
            size = int(parts[1])
            asyncio.ensure_future(self.other_port(addr, size))
        elif cmd == "TO":
            port, size = int(parts[1]), int(parts[2])
            delay = int(parts[3]) if len(parts) > 3 else 300
            asyncio.ensure_future(self.send_to(addr[0], port, size, delay))
        else:
            self.transport.sendto(b"ERR unknown " + cmd.encode(), addr)

    @staticmethod
    def padded(text: bytes, size: int) -> bytes:
        return (text + b"." * size)[:max(size, len(text))]

    async def send_burst(self, addr, count, size, gap):
        t0 = time.monotonic()
        for i in range(count):
            self.transport.sendto(pattern(i, size), addr)
            if gap:
                await asyncio.sleep(gap / 1000)
            elif i % 8 == 7:
                await asyncio.sleep(0)
        self.log(f"sent {count} x {size} bytes in {time.monotonic() - t0:.2f}s")

    async def other_port(self, addr, size):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.bind(("", 0))
            self.log(f"WRONGPORT from port {s.getsockname()[1]}")
            s.sendto(self.padded(b"WRONGPORT", size), addr)
        finally:
            s.close()
        await asyncio.sleep(0.3)
        self.transport.sendto(self.padded(b"RIGHTPORT", size), addr)

    async def send_to(self, host, port, size, delay):
        await asyncio.sleep(delay / 1000)
        self.log(f"-> {size} bytes to {host}:{port}")
        self.transport.sendto(pattern(0, size), (host, port))


async def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="0.0.0.0", help="address to listen on")
    ap.add_argument("--port", type=int, default=6464, help="TCP and UDP port")
    ap.add_argument("--idle", type=float, default=60, help="idle timeout per connection, seconds")
    ap.add_argument("-v", "--verbose", action="store_true", help="hex dump data")
    ap.add_argument("--soak-minutes", type=int, default=30, help="how long demo/soak.p8 runs (SOAKTIME)")
    ap.add_argument("--exit-on-done", action="store_true",
                    help="exit after a client sends DONE (exit code 0 if it reported no failures)")
    ap.add_argument("--timeout", type=float, default=0,
                    help="with --exit-on-done: give up after this many seconds (exit code 2)")
    args = ap.parse_args()

    srv = Server(args)
    tcp = await asyncio.start_server(srv.handle, args.host, args.port, reuse_address=True)
    loop = asyncio.get_running_loop()
    await loop.create_datagram_endpoint(lambda: UdpEcho(srv), local_addr=(args.host, args.port))
    print(f"{ts()} nettestd listening on {args.host}:{args.port} (tcp+udp)", flush=True)

    async with tcp:
        if args.exit_on_done:
            try:
                if args.timeout:
                    await asyncio.wait_for(srv.done_event.wait(), timeout=args.timeout)
                else:
                    await srv.done_event.wait()
            except asyncio.TimeoutError:
                print(f"{ts()} timed out waiting for DONE", flush=True)
                sys.exit(2)
            await asyncio.sleep(0.5)
            fail = 1
            try:
                fail = int(srv.done_summary.split()[1])
            except (AttributeError, IndexError, ValueError):
                pass
            sys.exit(0 if fail == 0 else 1)
        await tcp.serve_forever()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
