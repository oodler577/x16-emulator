#!/usr/bin/env python3
"""Boot a local flash image or official S3 Pro ZIP in esp-emu and probe IEC.

Requires esp-emu v1.6.0 with TCP co-simulation. No firmware downloads, no
changes to the input image. Network is restricted. Not an x16emu bridge.
"""
import argparse
import json
import hashlib
from pathlib import Path
import re
import socket
import struct
import subprocess
import tempfile
import time
import zipfile

FLASH_SIZE = 16 * 1024 * 1024
ATN, CLK, DATA, SRQ, RESET = 4, 5, 6, 7, 8
MASK = sum(1 << p for p in (ATN, CLK, DATA, SRQ, RESET))


def prepare(image, output):
    if image.suffix.lower() != ".zip":
        data = image.read_bytes()
        if len(data) != FLASH_SIZE:
            raise ValueError("Provide a merged 16 MiB S3 Pro flash image, or its official ZIP")
        output.write_bytes(data)
        return
    with zipfile.ZipFile(image) as z:
        manifest = json.loads(z.read("release.json"))
        flash = bytearray(b"\xff") * FLASH_SIZE
        ranges = []
        for item in manifest["files"]:
            name = item["filename"]
            part = z.getinfo(name)
            start = int(item["offset"], 16)
            end = start + part.file_size
            if not 0 <= start < end <= FLASH_SIZE or any(start < b and end > a for a, b in ranges):
                raise ValueError("Invalid or overlapping flash partitions")
            flash[start:end] = z.read(part)
            ranges.append((start, end))
        if not any(a == 0 for a, _ in ranges):
            raise ValueError("Missing S3 bootloader")
        print("Release:", manifest.get("version"), flush=True)
        output.write_bytes(flash)


def varint(n):
    data = bytearray()
    while n > 127:
        data.append((n & 127) | 128)
        n >>= 7
    data.append(n)
    return bytes(data)


def integer(field, value):
    return varint(field << 3) + varint(value)


def message(field, value):
    return varint((field << 3) | 2) + varint(len(value)) + value


def get_varint(data, i):
    n = shift = 0
    while shift < 64:
        byte = data[i]
        i += 1
        n |= (byte & 127) << shift
        if byte < 128:
            return n, i
        shift += 7
    raise ValueError("Invalid varint")


def fields(data):
    """Decode the integer and length-delimited fields used in this probe."""
    i = 0
    result = {}
    while i < len(data):
        key, i = get_varint(data, i)
        field, kind = key >> 3, key & 7
        if kind == 0:
            value, i = get_varint(data, i)
        elif kind == 2:
            size, i = get_varint(data, i)
            if i + size > len(data):
                raise ValueError("Invalid message size")
            value = data[i:i + size]
            i += size
        elif kind in (1, 5):
            i += 8 if kind == 1 else 4
            continue
        else:
            raise ValueError("Unknown wire type")
        result[field] = value
    return result


class Cosim:
    def __init__(self, sock):
        self.sock = sock
        self.stream = sock.makefile("rb")
        self.clock = 0
        self.pins = {}
        self.edges = []

    def send(self, data):
        self.sock.sendall(struct.pack("<I", len(data)) + data)

    def receive(self):
        header = self.stream.read(4)
        if len(header) != 4:
            raise EOFError("cosim disconnected")
        size, = struct.unpack("<I", header)
        if not 2 <= size <= 262144:
            raise ValueError("Invalid cosim frame length")
        data = self.stream.read(size)
        if len(data) != size:
            raise EOFError("Incomplete cosim frame")
        prefix, = struct.unpack("<H", data[:2])
        if prefix > size - 2:
            raise ValueError("Invalid cosim topic")
        return fields(data[2 + prefix:])

    def wait(self, kind):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            d = self.receive()
            self.clock = d.get(1, self.clock)
            if 3 in d:
                edge = fields(d[3])
                pin, high = edge.get(1, 0), edge.get(2, 0)
                self.pins[pin] = high
                self.edges.append((self.clock, pin, high))
            if kind in d:
                return fields(d[kind])
        raise TimeoutError("cosim did not acknowledge requested operation")

    def drive(self, pin, high):
        self.send(integer(1, self.clock) + message(6, integer(1, pin) + integer(2, high)))

    def grant(self, ns):
        self.edges.clear()
        self.send(message(40, integer(1, ns)))
        self.wait(41)

    def register(self):
        self.send(message(4, integer(1, 1) + message(2, b"x16-iec-probe") +
                          message(3, message(1, integer(1, MASK) + integer(2, MASK))) +
                          message(3, message(23, b""))))
        ack = self.wait(5)
        if ack.get(5) != 1 or ack.get(2) != b"esp32s3":
            raise RuntimeError(f"GPIO/time registration refused: {ack}")
        for pin in range(ATN, RESET + 1):
            self.pins[pin] = (ack.get(7, 0) >> pin) & 1
        self.wait(41)
        for pin in range(ATN, RESET + 1):
            self.drive(pin, 1)
        self.grant(50000)

    def probe(self, sweep=False, status=False, directory=False, prg=None):
        self.register()
        self.drive(ATN, 0)
        self.drive(CLK, 0)
        self.grant(300000)
        if self.pins.get(DATA) != 0:
            raise AssertionError("Firmware did not ACK attention on DATA")
        self.drive(ATN, 1)
        self.drive(CLK, 1)
        self.grant(300000)
        if self.pins.get(DATA) != 1:
            raise AssertionError("Firmware did not release DATA")
        print("IEC attention asserted and released: PASS", flush=True)
        if status or directory or prg is not None:
            master = IECMaster(self)
            master.read_status()
            if directory or prg is not None:
                master.read_directory()
            if prg is not None:
                name, reference = prg
                master.read_prg(name, Path(reference))
            return
        for quantum in ((1000, 10000, 100000, 1000000, 10000000) if sweep else (1000,)):
            count = 1000 if quantum < 1000000 else 100
            started = time.monotonic()
            for _ in range(count):
                self.grant(quantum)
            elapsed = time.monotonic() - started
            virtual = count * quantum / 1e9
            print(f"{count:,} x {quantum/1000:.0f} us grants: {elapsed:.3f}s wall, "
                  f"{virtual:.3f}s virtual, {elapsed/virtual:.2f}x real-time duration", flush=True)



class IECMaster:
    """A diagnostic IEC bus master, independent of the X16 CPU.

    20 us polling grants are shorter than nominal standard IEC bit holds.
    During the ready handshake (DATA held low), 100 us polling grants are
    permitted because a sender must wait to start transmitting. Timing-sensitive
    waits check that CLK did not transition twice in a grant. This is a
    single-controller diagnostic, not an electrical bus model or X16 bridge.
    """
    def __init__(self, cosim):
        self.bus = cosim

    def delay(self, us, *, sampling=False):
        self.bus.grant(us * 1000)
        if sampling and sum(pin == CLK for _, pin, _ in self.bus.edges) > 1:
            raise AssertionError("Multiple CLK transitions in one receive grant")

    def set(self, pin, high):
        self.bus.drive(pin, high)

    def wait_pin(self, pin, high, timeout_us, *, step_us=20):
        for _ in range((timeout_us + step_us - 1) // step_us):
            if self.bus.pins.get(pin) == high:
                return True
            self.delay(step_us, sampling=True)
        return self.bus.pins.get(pin) == high

    def require(self, pin, high, timeout_us, context, *, step_us=20):
        if not self.wait_pin(pin, high, timeout_us, step_us=step_us):
            raise AssertionError(f"{context}: pin {pin} did not reach {high}; {self.bus.pins}")

    def attention(self):
        self.set(ATN, 0)
        self.set(CLK, 0)
        self.delay(120)
        self.set(DATA, 1)
        self.delay(200)
        self.require(CLK, 1, 500000, "ATN talker clock release", step_us=50)
        self.require(DATA, 0, 1000, "ATN acknowledgment")

    def send_byte(self, value, eoi=False):
        # Under ATN, the receiving device releases DATA when ready.
        self.set(CLK, 1)
        self.delay(20)
        self.require(DATA, 1, 500000, "ready for byte", step_us=50)
        if eoi:
            self.require(DATA, 0, 1000, "EOI listener low")
            self.require(DATA, 1, 1000, "EOI listener high")
        for bit in range(8):
            self.set(CLK, 0)
            self.set(DATA, (value >> bit) & 1)
            self.delay(80)
            self.set(CLK, 1)
            self.delay(70)
        self.set(CLK, 0)
        self.set(DATA, 1)
        self.delay(20)
        self.require(DATA, 0, 1000, f"byte {value:02x} acknowledgment")

    def start_talk(self, unit, secondary):
        self.attention()
        self.send_byte(0x40 | unit)
        self.send_byte(0x60 | secondary)
        self.set(ATN, 1)
        self.set(DATA, 0)
        self.set(CLK, 1)
        self.delay(20)
        self.require(CLK, 0, 1000, "turnaround")
        # Wait for the talker to signal ready before releasing DATA.
        self.require(CLK, 1, 500000, "first byte ready", step_us=100)

    def receive_byte(self):
        # During readiness the host holds DATA low, so the talker must
        # wait for our release before it can begin a new byte.
        self.require(CLK, 1, 500000, "talker ready", step_us=100)
        self.set(DATA, 1)
        self.delay(20, sampling=True)
        eoi = not self.wait_pin(CLK, 0, 220)
        if eoi:
            self.set(DATA, 0)
            self.delay(80)
            self.set(DATA, 1)
            self.delay(20, sampling=True)
            self.require(CLK, 0, 1000, "EOI acknowledged")
        value = 0
        for bit in range(8):
            self.require(CLK, 1, 1000, f"stream bit {bit} high")
            value |= self.bus.pins[DATA] << bit
            self.require(CLK, 0, 1000, f"stream bit {bit} low")
        self.set(DATA, 0)
        self.delay(20, sampling=True)
        return value, eoi

    def read_stream(self, unit, secondary, limit):
        self.delay(1000)
        self.start_talk(unit, secondary)
        data = bytearray()
        for _ in range(limit):
            try:
                byte, eoi = self.receive_byte()
            except AssertionError as exc:
                raise AssertionError(f"After {len(data)} bytes on channel {secondary}: {bytes(data[-128:])!r}") from exc
            data.append(byte)
            if eoi:
                break
        else:
            raise AssertionError(f"No EOI in {limit} firmware bytes")
        print(f"Received {len(data)} bytes from device {unit} channel {secondary}; EOI", flush=True)
        self.attention()
        self.send_byte(0x5f)  # UNTALK
        self.set(ATN, 1)
        self.set(CLK, 1)
        self.delay(300)
        return data

    def read_status(self):
        data = self.read_stream(8, 15, 128)
        if not re.fullmatch(rb"[0-9]{2},[^,]+,[0-9]{2},[0-9]{2}\r", data):
            raise AssertionError(f"Invalid firmware DOS status: {data!r}")
        print(f"Actual firmware device 8 channel 15 status and EOI: {data!r}", flush=True)

    def load_channel_zero(self, name, limit):
        filename = name.encode("ascii")
        if not filename or len(filename) > 64:
            raise ValueError("Provide a 1–64 byte ASCII filename")
        self.attention()
        self.send_byte(0x28)  # LISTEN 8
        self.send_byte(0xf0)  # OPEN channel 0
        self.set(ATN, 1)
        self.delay(100)
        for i, byte in enumerate(filename):
            self.send_byte(byte, eoi=i == len(filename)-1)
        self.attention()
        self.send_byte(0x3f)  # UNLISTEN, opens directory
        self.set(ATN, 1)
        self.set(CLK, 1)
        self.delay(1000)
        data = self.read_stream(8, 0, limit)
        # Close the open channel (no payload).
        self.attention()
        self.send_byte(0x28)
        self.send_byte(0xe0)
        self.set(ATN, 1)
        self.set(CLK, 1)
        self.delay(300)
        return bytes(data)

    def read_directory(self):
        data = self.load_channel_zero("$", 4096)
        print(f"Directory received ({len(data)} bytes): {bytes(data)!r}", flush=True)
        if len(data) < 12 or data[-2:] != b"\0\0" or data[0:2] == b"\0\0":
            raise AssertionError("Directory does not have a BASIC load address and end marker")
        entries = []
        offset = 2
        while offset < len(data) - 2:
            if offset + 4 > len(data) or data[offset:offset+2] == b"\0\0":
                raise AssertionError("Malformed directory entry")
            end = data.index(0, offset+4)
            entries.append(data[offset+4:end])
            offset = end+1
        if offset != len(data)-2 or not entries:
            raise AssertionError("Incomplete directory stream")
        print(f"Validated {len(entries)} directory records", flush=True)

    def read_prg(self, name, reference):
        expected = reference.read_bytes()
        if not 2 < len(expected) <= 4096:
            raise ValueError("Use a small reference PRG (up to 4096 bytes)")
        started = time.monotonic()
        virtual_start = self.bus.clock
        received = self.load_channel_zero(name, len(expected)+1)
        elapsed = time.monotonic() - started
        virtual = (self.bus.clock - virtual_start) / 1e9
        if received != expected:
            raise AssertionError(f"PRG differs: {len(received)} received, {len(expected)} expected")
        print(f"Actual firmware PRG {name}: {len(received)} exact bytes, "
              f"SHA-256 {hashlib.sha256(received).hexdigest()}; "
              f"{elapsed:.2f}s wall, {virtual:.3f}s virtual", flush=True)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--esp-emu", type=Path, required=True)
    p.add_argument("--image", type=Path, required=True)
    p.add_argument("--log", type=Path, required=True, help="New diagnostic log filename")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--benchmark-sweep", action="store_true", help="Measure 1 us to 10 ms time grants")
    mode.add_argument("--iec-status", action="store_true", help="Read actual device 8 DOS status over IEC")
    mode.add_argument("--iec-directory", action="store_true", help="Read device 8 DOS status, then its root directory")
    mode.add_argument("--iec-prg", nargs=2, metavar=("IEC_NAME", "REFERENCE_PRG"),
                      help="Read status and directory, then compare a small firmware PRG byte-for-byte")
    args = p.parse_args()
    with tempfile.TemporaryDirectory(prefix="meatloaf-firmware-") as td, args.log.open("xb") as log:
        merged = Path(td) / "flash.bin"
        prepare(args.image, merged)
        proc = subprocess.Popen([str(args.esp_emu.resolve()), "--chip", "esp32s3",
                                 "--firmware", str(merged), "--psram-size", "8M",
                                 "--net", "user,restrict=yes", "--cosim-tcp", "127.0.0.1:0"],
                                cwd=td, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        try:
            limit = time.monotonic() + 30
            while time.monotonic() < limit:
                data = args.log.read_bytes()
                port = re.search(rb"tcp: listening on 127\.0\.0\.1:(\d+)", data)
                if port and b"READY." in data:
                    break
                if proc.poll() is not None:
                    raise RuntimeError("Firmware emulator exited; inspect the log")
                time.sleep(.05)
            else:
                raise TimeoutError("Firmware did not boot to READY; inspect the log")
            print("Original firmware booted to READY", flush=True)
            with socket.create_connection(("127.0.0.1", int(port[1])), timeout=5) as sock:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                Cosim(sock).probe(args.benchmark_sweep, args.iec_status, args.iec_directory, args.iec_prg)
        finally:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    main()
