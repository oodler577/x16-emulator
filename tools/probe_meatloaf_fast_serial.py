#!/usr/bin/env python3
"""Isolated controller test for the experimental real Meatloaf firmware.

No native backend, no mocked file payloads. CLK/DATA/ATN command and EOI
handshakes are conventional IEC; data uses eight SRQ clocks, MSB first.
Runs against an actual booted image using esp-emu TCP TimeClaim.
Not the X16 guest, nor the C128 U0 block command set.
"""
import argparse
import hashlib
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import time
from probe_meatloaf_firmware import (
    ATN, CLK, DATA, SRQ, Cosim, IECMaster, fields, prepare,
)


class AuditedCosim(Cosim):
    def wait(self, kind):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            frame = self.receive()
            self.clock = frame.get(1, self.clock)
            if 3 in frame:
                edge = fields(frame[3])
                pin, high = edge.get(1, 0), edge.get(2, 0)
                self.pins[pin] = high
                self.edges.append((self.clock, pin, high))
            if 2 in frame:
                sync = fields(frame[2])
                if any(sync.get(i, 0) for i in (1, 3, 4)):
                    raise AssertionError(f"Co-simulation timing loss: {sync}")
            if 9 in frame:
                raise AssertionError("Firmware reset")
            if kind in frame:
                return fields(frame[kind])
        raise TimeoutError("Cosim acknowledgment timeout")


class FastMaster(IECMaster):
    def __init__(self, bus, slow_filename=False):
        super().__init__(bus)
        self.slow_filename=slow_filename
        self.rx_bytes = self.tx_bytes = 0
        self.periods = []

    def preamble(self):
        for pin in (ATN, CLK, DATA, SRQ):
            self.set(pin, 1)
        self.delay(200)
        if any(self.bus.pins.get(pin) != 1 for pin in (ATN, CLK, DATA, SRQ)):
            raise AssertionError("Bus not idle at fast serial preamble")
        self.shift_out(0xff)
        self.delay(10)

    def shift_out(self, value):
        for bit in range(7, -1, -1):
            self.set(SRQ, 0)
            self.set(DATA, (value >> bit) & 1)
            self.delay(5)
            self.set(SRQ, 1)
            self.delay(5)
        self.set(DATA, 1)

    def start_talk(self, unit, secondary):
        self.preamble()
        super().start_talk(unit, secondary)

    def edge_samples(self, start_data, start_srq, edges, dest):
        data, srq = start_data, start_srq
        for stamp, pin, high in edges:
            if pin == DATA:
                data = high
            if pin == SRQ:
                if srq == high:
                    raise AssertionError("Duplicate SRQ edge")
                srq = high
                dest.append((stamp, high, data))
        return data, srq

    def collect(self, predicate, timeout_us, initial_data, initial_srq, edges):
        data, srq = initial_data, initial_srq
        for elapsed in range(0, timeout_us, 2):
            if predicate():
                return data, srq
            self.delay(2)
            data, srq = self.edge_samples(data, srq, self.bus.edges, edges)
        if predicate():
            return data, srq
        raise AssertionError(f"Fast serial timed out, GPIO={self.bus.pins}, edges={edges[-20:]}")

    def decode(self, edges):
        if len(edges) != 16 or [e[1] for e in edges] != [0, 1]*8:
            raise AssertionError(f"Expected eight complete SRQ clocks: {edges}")
        value = 0
        for i, (stamp, high, data) in enumerate(edges):
            if i:
                dt = stamp-edges[i-1][0]
                if not 2500 <= dt <= 30000:
                    raise AssertionError(f"Out-of-range firmware SRQ half period: {dt}ns")
                self.periods.append(dt)
            if high:
                value = (value << 1) | data
        return value

    def receive_byte(self):
        self.require(CLK, 1, 500000, "fast talker ready", step_us=100)
        edges = []
        data, srq = self.bus.pins[DATA], self.bus.pins[SRQ]
        self.set(DATA, 1)
        try:
            data,srq = self.collect(lambda: self.bus.pins[CLK] == 0,
                                    220, data, srq, edges)
            eoi = False
        except AssertionError:
            if edges or self.bus.pins[CLK] != 1:
                raise
            eoi = True
            self.set(DATA, 0)
            self.delay(80)
            self.set(DATA, 1)
            data,srq = self.bus.pins[DATA], self.bus.pins[SRQ]
            data,srq = self.collect(lambda: self.bus.pins[CLK] == 0,
                                    1000,data,srq,edges)
        self.collect(lambda: len(edges)>=16, 1500, data,srq,edges)
        value = self.decode(edges)
        self.set(DATA, 0)
        self.delay(20)
        self.rx_bytes += 1
        return value, eoi

    def fast_filename(self, name):
        # Deliberate diagnostic split: conventional OPEN/LISTEN can be
        # used to isolate fast TALK reads when fast LISTEN remains broken.
        if not self.slow_filename:
            self.preamble()
        self.attention()
        self.send_byte(0x28)
        self.send_byte(0xf0)
        self.set(ATN, 1)
        self.delay(100)
        for i, value in enumerate(name):
            if self.slow_filename:
                self.send_byte(value,eoi=i==len(name)-1)
                continue
            edges = []
            data,srq = self.bus.pins[DATA],self.bus.pins[SRQ]
            self.set(CLK, 1)
            if i == 0:
                self.collect(lambda: len(edges)>=16, 1000,data,srq,edges)
                if self.decode(edges) != 0:
                    raise AssertionError("Fast listener did not acknowledge with $00")
            self.require(DATA, 1, 500000, "fast listener ready", step_us=2)
            if i == len(name)-1:
                self.require(DATA, 0, 1000, "fast EOI acknowledgment low", step_us=2)
                self.require(DATA, 1, 1000, "fast EOI acknowledgment high", step_us=2)
            self.set(CLK, 0)
            self.shift_out(value)
            self.require(DATA, 0, 1000, "fast byte acknowledgment", step_us=2)
            self.tx_bytes += 1
        self.attention()
        self.send_byte(0x3f)
        self.set(ATN, 1)
        self.set(CLK, 1)
        self.delay(1000)

    def load_channel_zero(self, name, limit):
        self.fast_filename(name.encode("ascii"))
        data = self.read_stream(8, 0, limit)
        self.attention()
        self.send_byte(0x28)
        self.send_byte(0xe0)
        self.set(ATN, 1)
        self.set(CLK, 1)
        self.delay(300)
        # Explicitly terminate the close LISTEN before trying the next
        # capability preamble; a preamble must begin on an idle bus.
        self.attention()
        self.send_byte(0x3f)
        self.set(ATN, 1)
        self.set(CLK, 1)
        self.delay(300)
        return bytes(data)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for item in ("esp-emu","image","log","reference"):
        p.add_argument("--"+item,required=True,type=Path)
    p.add_argument("--slow-filename",action="store_true",
                   help="Isolate actual fast TALK reads using standard IEC OPEN filename writes")
    p.add_argument("--directory-first",action="store_true",
                   help="Start with a directory before any fast status transaction")
    a = p.parse_args()
    with tempfile.TemporaryDirectory(prefix="meatloaf-fast-serial-") as td:
        flash = Path(td)/"flash.bin"
        prepare(a.image, flash)
        with a.log.open("xb") as log:
            child = subprocess.Popen([str(a.esp_emu.resolve()),"--chip","esp32s3",
                "--firmware",str(flash),"--psram-size","8M","--net","user,restrict=yes",
                "--cosim-tcp","127.0.0.1:0"],cwd=td,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic()+90
                while time.monotonic()<deadline:
                    raw=a.log.read_bytes()
                    port=re.search(rb"tcp: listening on 127\.0\.0\.1:(\d+)",raw)
                    if port and b"READY." in raw:
                        break
                    if child.poll() is not None: raise RuntimeError("Firmware exited")
                    time.sleep(.1)
                else: raise TimeoutError("Firmware boot deadline")
                with socket.create_connection(("127.0.0.1",int(port[1])),timeout=5) as sock:
                    sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
                    bus=AuditedCosim(sock)
                    bus.register()
                    master=FastMaster(bus,a.slow_filename)
                    started=time.monotonic()
                    origin=bus.clock
                    if not a.directory_first:
                        master.read_status()
                    master.read_directory()
                    master.read_prg("WEDGE",a.reference)
                    IECMaster(bus).read_status() # standard fallback after fast transactions
                    bus.grant(1000000) # final ClockSync audit
                    print(f"Fast serial ({'standard' if a.slow_filename else 'fast'} OPEN) end-to-end: TX={master.tx_bytes}, RX={master.rx_bytes}, "
                          f"half-period {min(master.periods)}..{max(master.periods)} ns, "
                          f"elapsed {(bus.clock-origin)/1e9:.3f}s virtual, "
                          f"{time.monotonic()-started:.2f}s wall; standard fallback PASS",flush=True)
            finally:
                child.terminate()
                try: child.wait(5)
                except subprocess.TimeoutExpired:
                    child.kill(); child.wait()


if __name__ == "__main__":
    main()
