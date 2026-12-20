#!/usr/bin/env python3
"""Run stock X16 BASIC against the original S3 Pro image in an isolated probe.

The X16 research endpoint samples firmware output at polled VIA reads and
delivers host drive transitions at instruction boundaries. It starts the
time mapping at first ATN. The opt-in in-process terminal experiment
propagates SRQ notification edges to VIA1 CB1; reset, persistence and CBM
burst serial are not implemented. Never use this as a released backend.
"""
import argparse
import hashlib
import os
from pathlib import Path
import re
import selectors
import socket
import subprocess
import tempfile
import time

from probe_meatloaf_firmware import Cosim, prepare, ATN, CLK, DATA
from retime_r49_iec import retime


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


def make_script(a, work):
    # The guest reads real firmware status with KERNAL OPEN/GET#/CLOSE. No
    # status bytes are synthesized by this controller.
    script = work / "probe.bas"
    commands = ('10 OPEN15,8,15\n'
                '20 GET#15,A$:PRINT A$;:IF ST=0 THEN 20\n'
                '30 CLOSE15:PRINT "FIRMWARE-";"DONE"\nRUN\n')
    finished = b"FIRMWARE-DONE"
    if a.prg_reference:
        # Call the stock KERNAL LOAD entry from a tiny machine-language
        # routine in unbanked RAM, relocatable SA=0 to $7000. The target
        # is a C64 payload: verify bytes and return address, never RUN it.
        reference = a.prg_reference.read_bytes()
        if not 2 < len(reference) <= 4096:
            raise ValueError("Use a small reference PRG of at most 4096 bytes")
        name = b"WEDGE"
        code = [
            0xa9, len(name), 0xa2, 0, 0xa0, 0x80, 0x20, 0xbd, 0xff, # SETNAM
            0xa9, 1, 0xa2, 8, 0xa0, 0, 0x20, 0xba, 0xff, # SETLFS, SA=0
            0xa9, 0, 0xa2, 0, 0xa0, 0x70, 0x20, 0xd5, 0xff, # LOAD
            0x08, 0x68, 0x8d, 0x00, 0x81, # PHP/PLA; store flags
            0x8e, 0x01, 0x81, 0x8c, 0x02, 0x81, 0x60, # STX/STY/RTS
        ]
        assert len(code) == 0x27
        # Recompute name address from exact routine length.
        code[3] = len(code)
        code.extend(name)
        commands = commands.replace('30 CLOSE15:PRINT "FIRMWARE-";"DONE"\nRUN\n',
                                    '30 CLOSE15:PRINT "FIRMWARE-";"DONE"\n')
        commands += (f"40 FOR I=0 TO {len(code)-1}:READ B:POKE 32768+I,B:NEXT\n"
                     "50 SYS 32768\n"
                     '51 PRINT "PRG-RESULT:";(PEEK(33024) AND 1);PEEK(33025)+256*PEEK(33026)\n'
                     '60 PRINT "PRG-BYTES:"\n'
                     f"61 FOR I=0 TO {len(reference)-3}:PRINT PEEK(28672+I);:NEXT:PRINT\n"
                     '70 PRINT "PRG-";"DONE":END\n')
        for offset in range(0, len(code), 12):
            commands += str(80+offset) + " DATA " + ",".join(str(b) for b in code[offset:offset+12]) + "\n"
        commands += "RUN\n"
        finished = b"PRG-DONE"
    if a.directory or a.filtered_directory:
        directory = "$:WEDGE" if a.filtered_directory else "$"
        commands += f'LOAD"{directory}",8\nLIST\n'
        finished = b"MBYTES FREE."
    if a.ml_directory:
        commands += 'OPEN15,8,15,"CD:ML:X16DEMO64":CLOSE15\nLOAD"$",8\nLIST\n'
        finished = b"BLOCKS FREE."
    if a.terminal_fixture:
        commands = f"SYS2061\nTCP://192.168.4.1:{a.terminal_fixture}\n"
        finished = b"PTERM-WELCOME"
    # The emulator consumes keystrokes, not text lines. CRLF feeds PTERM
    # an extra Return after SYS and causes an empty connect address. Force
    # the same LF-only guest input on Windows as on Unix.
    script.write_bytes(commands.encode("ascii"))
    return script, finished


def drive_x16(a, work, bus):
    script, finished = make_script(a, work)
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
        validate_guest(a, guestlog)
    finally:
        print(f"X16 bridge: {count} exchanges, {edges} observed firmware edges, "
              f"{ns_total/1e9:.6f}s virtual, {time.monotonic()-start:.2f}s wall", flush=True)
        stop(child)
        for fd in (rx, tx, reply_rx, reply_tx):
            if fd >= 0:
                os.close(fd)


def validate_guest(a, guestlog):
    data = guestlog.read_bytes()
    if a.terminal_fixture:
        if b"PTERM-WELCOME" not in data:
            raise AssertionError("Actual firmware did not deliver terminal fixture bytes")
        print(f"R49 {a.mhz} MHz actual firmware PTERM-X16 receive: PASS", flush=True)
        return
    # A stock R49 boot tries AUTOBOOT.X16 on device 8. That can clear
    # the power-on 73 status before the BASIC program reads channel 15.
    if not re.search(rb"(?:73,MEATLOAF CBM [0-9.]+|00, *OK),00,00\r+FIRMWARE-DONE", data) or b"ERROR" in data:
        raise AssertionError(f"Guest did not read the expected firmware status: {data[-2000:]!r}")
    print(f"R49 {a.mhz} MHz actual firmware DOS status: PASS", flush=True)
    if a.prg_reference:
        expected = a.prg_reference.read_bytes()[2:]
        result = re.search(rb"PRG-RESULT:[ \r\x1d]*(\d+)[ \r\x1d]+(\d+)", data)
        payload = re.search(rb"PRG-BYTES:(.*?)PRG-DONE", data, re.S)
        if not result or int(result[1]) != 0 or int(result[2]) != 0x7000+len(expected) or not payload:
            raise AssertionError(f"KERNAL LOAD failed or end address wrong: {data[-2000:]!r}")
        actual = bytes(map(int, re.findall(rb"\d+", payload[1])))
        if actual != expected:
            raise AssertionError(f"KERNAL LOAD bytes differ: read {len(actual)}, expected {len(expected)}")
        print(f"R49 {a.mhz} MHz firmware WEDGE LOAD: PASS ({len(actual)} payload bytes, "
              f"SHA-256 {hashlib.sha256(actual).hexdigest()})", flush=True)
    if a.ml_directory:
        expected = [b"FM", b"DHUNTER", b"PETINVADERS", b"PETAXIAN", b"TRAINYARD", b"TEHTRIZ", b"CRAZYPONG", b"X16CLOCK", b"STARFIELD"]
        listing = data.split(b"LOADING FROM $", 1)[-1]
        names = [name.rstrip() for name in re.findall(rb'"([^"\r]*)"', listing)]
        if [name for name in names if name in expected] != expected or b"BLOCKS FREE." not in listing:
            raise AssertionError(f"Live ML:X16DEMO64 listing differs from public D64: {names!r}")
        print(f"R49 {a.mhz} MHz actual firmware ML:X16DEMO64: PASS", flush=True)
    if a.directory or a.filtered_directory:
        if not all(item in data for item in (b'"MEATLOAF CBM', b'"WEDGE"', b"PRG", b"MBYTES FREE.")):
            raise AssertionError(f"Guest directory missing firmware entries: {data[-2000:]!r}")
        listing = data.split(b"LOADING FROM $", 1)[-1]
        names = [name.rstrip() for name in re.findall(rb'"([^"\r]*)"', listing)]
        expected = [b"MEATLOAF CBM", b"WEDGE"] if a.filtered_directory else [
            b"MEATLOAF CBM", b"NETWORK", b"DOS 5.1", b"FB128", b"FB16",
            b"FB20-3K", b"FB20-8K", b"FB20-MC", b"FB20", b"FB64DTV",
            b"FB64", b"FBPET", b"FB", b"MEATLOAF.URL", b"WEDGE", b"WIFI-C128",
            b"WIFI-C16", b"WIFI-C64", b"WIFI-VIC20", b"WIFI",
        ]
        if names != expected:
            raise AssertionError(f"Firmware listing incomplete or differs: {names!r}")
        label = "filtered directory" if a.filtered_directory else "root directory"
        print(f"R49 {a.mhz} MHz actual firmware {label} LOAD and LIST: PASS", flush=True)


def drive_wasm(a, work, merged):
    """Direct WASM bridge. The two children share the anonymous pipes."""
    script, finished = make_script(a, work)
    guestlog = a.output / "guest.log"
    firmwarelog = a.output / "firmware.log"
    rx, tx = os.pipe()
    reply_rx, reply_tx = os.pipe()
    child = bridge = None
    start = time.monotonic()
    try:
        env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy",
                   X16_RESEARCH_IEC_TX_FD=str(tx), X16_RESEARCH_IEC_RX_FD=str(reply_rx))
        with firmwarelog.open("xb") as fw, guestlog.open("xb") as out:
            bridge = subprocess.Popen(["node", str(Path(__file__).with_name("wasm_firmware_bridge.mjs")),
                                       str(a.wasm_module), str(merged), str(a.output / "bridge.tsv")],
                                      cwd=work, stdin=rx, stdout=reply_tx, stderr=fw)
            child = subprocess.Popen([str(a.x16emu), "-rom", str(a.rom), "-mhz", str(a.mhz),
                                      "-nohostfs", "-research-firmware-iec", "-warp", "-echo", "raw",
                                      "-sound", "none", "-bas", str(script)],
                                     cwd=work, env=env, pass_fds=(tx, reply_rx),
                                     stdout=out, stderr=subprocess.STDOUT)
            for fd in (rx, tx, reply_rx, reply_tx):
                os.close(fd)
            rx = tx = reply_rx = reply_tx = -1
            while time.monotonic() - start < a.timeout:
                data = guestlog.read_bytes()
                marker = data.find(finished)
                if marker >= 0 and b"READY." in data[marker + len(finished):]:
                    break
                if child.poll() is not None or bridge.poll() is not None:
                    raise RuntimeError("WASM or X16 child exited early; inspect logs")
                time.sleep(.05)
            else:
                raise TimeoutError(f"WASM probe reached {a.timeout}s wall-time limit")
        validate_guest(a, guestlog)
        # Close the X16 side first, giving the WASM process EOF so it can
        # report and validate transport counters before being terminated.
        stop(child)
        child = None
        if bridge.wait(5) != 0:
            raise RuntimeError("WASM bridge reported a failure or late/dropped event")
        print(f"WASM probe total (including boot): {time.monotonic()-start:.2f}s wall", flush=True)
    finally:
        stop(child)
        for fd in (rx, tx, reply_rx, reply_tx):
            if fd >= 0:
                os.close(fd)
        if bridge is not None and bridge.poll() is None:
            try:
                bridge.wait(5) # EOF lets the bridge flush its diagnostic trace
            except subprocess.TimeoutExpired:
                stop(bridge)


def drive_inprocess(a, work, merged):
    script, finished = make_script(a, work)
    guestlog = a.output / "guest.log"
    firmwarelog = a.output / "firmware.log"
    start = time.monotonic()
    env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
    if not a.terminal_fixture:
        # Keep unrelated shell variables from enabling terminal-only behavior.
        env.pop("X16_RESEARCH_SRQ", None)
        env.pop("X16_RESEARCH_PTERM_PRG", None)
    else:
        env["X16_RESEARCH_SRQ"] = "1"
        env["X16_RESEARCH_PTERM_PRG"] = str(Path(__file__).resolve().parent.parent / "demos/meatloaf/PTERM-X16.PRG")
    with firmwarelog.open("xb") as fw, guestlog.open("xb") as out:
        child = subprocess.Popen(["node", str(Path(__file__).resolve().with_name("wasm_firmware_bridge.mjs")),
                                  str(a.wasm_module), str(merged), str(a.output / "bridge.tsv"),
                                  str(a.node_addon), str(a.rom), str(a.mhz), str(script), finished.decode("ascii")],
                                 cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=fw)
        try:
            if child.wait(a.timeout) != 0:
                raise RuntimeError("In-process firmware or X16 failed; inspect logs")
        finally:
            stop(child)
    validate_guest(a, guestlog)
    if a.terminal_fixture:
        srq_edges = [line for line in (a.output / "bridge.tsv").read_text().splitlines() if "\tfirmware\t7\t" in line]
        if not any(line.endswith("\t0") for line in srq_edges) or not any(line.endswith("\t1") for line in srq_edges):
            raise AssertionError("Terminal payload received, but no original firmware SRQ pulse captured")
        print(f"Actual firmware SRQ notification: PASS ({len(srq_edges)} observed edges)", flush=True)
    print(f"In-process WASM probe total (including boot): {time.monotonic()-start:.2f}s wall", flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("image", "x16emu", "rom", "output"):
        p.add_argument("--" + name, type=lambda x: Path(x).resolve(), required=True)
    backend = p.add_mutually_exclusive_group(required=True)
    backend.add_argument("--esp-emu", type=lambda x: Path(x).resolve(), help="Native TCP co-simulation reference")
    backend.add_argument("--wasm-module", type=lambda x: Path(x).resolve(), help="Published esp_emu.js module beside its WASM binary (Node.js)")
    p.add_argument("--node-addon", type=lambda x: Path(x).resolve(), help="Optional isolated Node X16 addon for in-process WASM mode")
    p.add_argument("--mhz", type=int, choices=(2, 8), default=8, help="8 MHz uses stock R49; 2 MHz automatically uses a private calibrated R49 copy")
    p.add_argument("--timeout", type=int, default=240)
    timing = p.add_mutually_exclusive_group()
    timing.add_argument("--retime-r49-iec", action="store_true", help="At 2 MHz: calibrate the private R49 copy (now the default)")
    timing.add_argument("--stock-r49-iec", action="store_true", help="At 2 MHz: diagnostic only; reproduce the known stock IEC timing failure")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--terminal-fixture", type=int, metavar="TCP_PORT", help="Run PTERM-X16 with the controlled local fixture and capture a real SRQ notification")
    group.add_argument("--ml-directory", action="store_true", help="Live read-only ML:X16DEMO64 directory experiment; requires a scoped local relay")
    group.add_argument("--directory", action="store_true", help="Also load and list the original firmware root directory")
    group.add_argument("--filtered-directory", action="store_true", help="Also load and list the shorter $:WEDGE firmware directory")
    group.add_argument("--prg-reference", type=lambda x: Path(x).resolve(), help="KERNAL LOAD WEDGE and verify against this pinned reference PRG")
    a = p.parse_args()
    relay = os.environ.get("X16_RESEARCH_RELAY_URL")
    if (a.ml_directory or a.terminal_fixture) and (not a.node_addon or not relay):
        p.error("Network tests require --node-addon and an explicit scoped local relay")
    if relay and not (a.ml_directory or a.terminal_fixture):
        p.error("The research relay is permitted only for scoped network tests")
    if a.terminal_fixture is not None and not 1024 <= a.terminal_fixture <= 65535:
        p.error("Terminal fixture requires a nonprivileged port")
    if a.node_addon and not a.wasm_module:
        p.error("--node-addon requires --wasm-module")
    if (a.retime_r49_iec or a.stock_r49_iec) and a.mhz != 2:
        p.error("IEC timing overrides are only for 2 MHz")
    a.output.mkdir()
    with tempfile.TemporaryDirectory(prefix="x16-firmware-probe-") as td:
        work = Path(td)
        if a.mhz == 2 and not a.stock_r49_iec:
            copy = work / "r49-2mhz-iec.bin"
            retime(a.rom, copy)
            a.rom = copy
        elif a.stock_r49_iec:
            print("Diagnostic: uncalibrated stock R49 IEC timing at 2 MHz; failure is expected", flush=True)
        merged = work / "flash.bin"
        prepare(a.image, merged)
        if a.wasm_module:
            if a.node_addon:
                drive_inprocess(a, work, merged)
            else:
                drive_wasm(a, work, merged)
            return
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
