#!/usr/bin/env python3
"""Run stock X16 BASIC against the original S3 Pro image in an isolated probe.

The X16 research endpoint samples firmware output at polled VIA reads and
delivers host drive transitions at instruction boundaries. It starts the
time mapping at first ATN, has no SRQ/reset/persistent storage support, and
must not be used as an interactive or released firmware backend.
"""
import argparse
import os
from pathlib import Path
import re
import selectors
import socket
import subprocess
import tempfile
import time

from probe_meatloaf_firmware import Cosim, prepare, ATN, CLK, DATA


def stop(proc):
    if proc is None:
        return
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(5)


def boot(esp, logfile):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        data = logfile.read_bytes()
        port = re.search(rb"tcp: listening on 127\.0\.0\.1:(\d+)", data)
        if port and b"READY." in data:
            return int(port[1])
        if esp.poll() is not None:
            break
        time.sleep(.05)
    raise RuntimeError("Original firmware did not reach READY; see firmware log")


def drive_x16(a, work, bus):
    # The guest reads real firmware status with KERNAL OPEN/GET#/CLOSE. No
    # status bytes are synthesized by this controller.
    script = work / "probe.bas"
    commands = ('10 OPEN15,8,15\n'
                '20 GET#15,A$:PRINT A$;:IF ST=0 THEN 20\n'
                '30 CLOSE15:PRINT "FIRMWARE-";"DONE"\nRUN\n')
    finished = b"FIRMWARE-DONE"
    if a.directory or a.filtered_directory:
        directory = "$:WEDGE" if a.filtered_directory else "$"
        commands += f'LOAD"{directory}",8\nLIST\n'
        finished = b"MBYTES FREE."
    script.write_text(commands, encoding="ascii")
    guestlog = a.output / "guest.log"
    rx, tx = os.pipe()
    reply_rx, reply_tx = os.pipe()
    child = None
    levels = 7
    count = ns_total = edges = 0
    start = time.monotonic()
    last_check = 0
    try:
        env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy",
                   X16_RESEARCH_IEC_TX_FD=str(tx), X16_RESEARCH_IEC_RX_FD=str(reply_rx))
        with guestlog.open("xb") as out:
            child = subprocess.Popen([str(a.x16emu), "-rom", str(a.rom), "-mhz", str(a.mhz),
                                      "-nohostfs", "-research-firmware-iec",
                                      "-warp", "-echo", "raw", "-sound", "none", "-bas", str(script)],
                                     cwd=work, env=env, pass_fds=(tx, reply_rx),
                                     stdout=out, stderr=subprocess.STDOUT)
            os.close(tx)
            tx = -1
            os.close(reply_rx)
            reply_rx = -1
            pending = bytearray()
            with selectors.DefaultSelector() as sel:
                sel.register(rx, selectors.EVENT_READ)
                with (a.output / "bridge.tsv").open("x", encoding="ascii", buffering=1) as trace:
                    trace.write("virtual_ns\tendpoint\tline\tlevel\n")
                    clock_origin = bus.clock
                    while time.monotonic() - start < a.timeout:
                        now = time.monotonic()
                        if now - last_check > .1:
                            last_check = now
                            data = guestlog.read_bytes()
                            marker = data.find(finished)
                            if marker >= 0 and b"READY." in data[marker + len(finished):]:
                                break
                        if child.poll() is not None:
                            raise RuntimeError("X16 probe exited early")
                        if not sel.select(.1):
                            continue
                        chunk = os.read(rx, 4096)
                        if not chunk:
                            raise EOFError("X16 probe pipe closed")
                        pending.extend(chunk)
                        if len(pending) > 4096:
                            raise ValueError("Oversize X16 probe request")
                        while b"\n" in pending:
                            line, rest = pending.split(b"\n", 1)
                            pending = bytearray(rest)
                            ns, new_levels = map(int, line.split())
                            if not 0 <= ns <= 10_000_000_000 or not 0 <= new_levels <= 7:
                                raise ValueError("Invalid X16 probe request")
                            # Advance with the OLD host drive state, then
                            # apply newly observed drive changes at the boundary.
                            ns_total += ns
                            while ns:
                                step = min(ns, 1_000_000)
                                bus.grant(step)
                                for timestamp, pin, high in bus.edges:
                                    if pin in (ATN, CLK, DATA):
                                        trace.write(f"{timestamp-clock_origin}\tfirmware\t{pin}\t{high}\n")
                                        edges += 1
                                ns -= step
                            for bit, pin in ((4, ATN), (2, CLK), (1, DATA)):
                                if (new_levels ^ levels) & bit:
                                    high = int(bool(new_levels & bit))
                                    trace.write(f"{ns_total}\thost\t{pin}\t{high}\n")
                                    bus.drive(pin, high)
                            levels = new_levels
                            inputs = (bus.pins[CLK] << 1) | bus.pins[DATA]
                            os.write(reply_tx, f"{inputs}\n".encode("ascii"))
                            count += 1
                            if count % 10000 == 0:
                                print(f"{count} exchanges; {ns_total/1e9:.6f}s virtual; {edges} edges; "
                                      f"{time.monotonic()-start:.1f}s wall", flush=True)
                    else:
                        raise TimeoutError(f"X16 probe reached {a.timeout}s wall-time limit")
        data = guestlog.read_bytes()
        # A stock R49 boot tries AUTOBOOT.X16 on device 8. That can clear
        # the power-on 73 status before the BASIC program reads channel 15.
        if not re.search(rb"(?:73,MEATLOAF CBM [0-9.]+|00, *OK),00,00\r+FIRMWARE-DONE", data) or b"ERROR" in data:
            raise AssertionError(f"Guest did not read the expected firmware status: {data[-2000:]!r}")
        print(f"R49 {a.mhz} MHz actual firmware DOS status: PASS", flush=True)
        if a.directory or a.filtered_directory:
            if not all(item in data for item in (b'"MEATLOAF CBM', b'"WEDGE"', b"PRG", b"MBYTES FREE.")):
                raise AssertionError(f"Guest directory missing firmware entries: {data[-2000:]!r}")
            if a.filtered_directory and b'"FB128"' in data:
                raise AssertionError("Firmware directory filter did not take effect")
            label = "filtered directory" if a.filtered_directory else "root directory"
            print(f"R49 {a.mhz} MHz actual firmware {label} LOAD and LIST: PASS", flush=True)
    finally:
        print(f"X16 bridge: {count} exchanges, {edges} observed firmware edges, "
              f"{ns_total/1e9:.6f}s virtual, {time.monotonic()-start:.2f}s wall", flush=True)
        stop(child)
        for fd in (rx, tx, reply_rx, reply_tx):
            if fd >= 0:
                os.close(fd)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("esp-emu", "image", "x16emu", "rom", "output"):
        p.add_argument("--" + name, type=lambda x: Path(x).resolve(), required=True)
    p.add_argument("--mhz", type=int, choices=(2, 8), default=2)
    p.add_argument("--timeout", type=int, default=240)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--directory", action="store_true", help="Also load and list the original firmware root directory")
    group.add_argument("--filtered-directory", action="store_true", help="Also load and list the shorter $:WEDGE firmware directory")
    a = p.parse_args()
    a.output.mkdir()
    with tempfile.TemporaryDirectory(prefix="x16-firmware-probe-") as td:
        work = Path(td)
        merged = work / "flash.bin"
        prepare(a.image, merged)
        log = a.output / "firmware.log"
        # The input image and original emulator installs remain untouched.
        with log.open("xb") as out:
            esp = subprocess.Popen([str(a.esp_emu), "--chip", "esp32s3", "--firmware", str(merged),
                                    "--psram-size", "8M", "--net", "user,restrict=yes",
                                    "--cosim-tcp", "127.0.0.1:0"],
                                   cwd=work, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)
            try:
                port = boot(esp, log)
                with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    bus = Cosim(sock)
                    bus.register()
                    drive_x16(a, work, bus)
            finally:
                stop(esp)


if __name__ == "__main__":
    main()
