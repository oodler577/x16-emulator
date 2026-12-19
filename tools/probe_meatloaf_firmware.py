#!/usr/bin/env python3
"""Boot a local flash image or official S3 Pro ZIP in esp-emu and probe IEC.

Requires esp-emu v1.6.0 with TCP co-simulation. No firmware downloads, no
changes to the input image. Network is restricted. Not an x16emu bridge.
"""
import argparse
import json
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
                self.pins[edge.get(1, 0)] = edge.get(2, 0)
            if kind in d:
                return fields(d[kind])
        raise TimeoutError("cosim did not acknowledge requested operation")

    def drive(self, pin, high):
        self.send(integer(1, self.clock) + message(6, integer(1, pin) + integer(2, high)))

    def grant(self, ns):
        self.send(message(40, integer(1, ns)))
        self.wait(41)

    def probe(self, sweep=False):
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
        for quantum in ((1000, 10000, 100000, 1000000, 10000000) if sweep else (1000,)):
            count = 1000 if quantum < 1000000 else 100
            started = time.monotonic()
            for _ in range(count):
                self.grant(quantum)
            elapsed = time.monotonic() - started
            virtual = count * quantum / 1e9
            print(f"{count:,} x {quantum/1000:.0f} us grants: {elapsed:.3f}s wall, "
                  f"{virtual:.3f}s virtual, {elapsed/virtual:.2f}x real-time duration", flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--esp-emu", type=Path, required=True)
    p.add_argument("--image", type=Path, required=True)
    p.add_argument("--log", type=Path, required=True, help="New diagnostic log filename")
    p.add_argument("--benchmark-sweep", action="store_true", help="Measure 1 us to 10 ms time grants")
    args = p.parse_args()
    with tempfile.TemporaryDirectory(prefix="meatloaf-firmware-") as td, args.log.open("xb") as log:
        merged = Path(td) / "flash.bin"
        prepare(args.image, merged)
        proc = subprocess.Popen([str(args.esp_emu.resolve()), "--chip", "esp32s3",
                                 "--firmware", str(merged), "--psram-size", "8M",
                                 "--net", "user,restrict=yes", "--cosim-tcp", "127.0.0.1:0"],
                                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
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
                Cosim(sock).probe(args.benchmark_sweep)
        finally:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    main()
