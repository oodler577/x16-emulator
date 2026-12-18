#!/usr/bin/env python3
"""Exercise the stock Calypso driver on the real emulator using loopback."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
import socket
import subprocess
from tempfile import TemporaryDirectory

NET_BIN_SHA256 = "d72b018201759aa1d772cffaff483883e5cf885f6b93aa6274b62dfc6268b1bb"


def serve(listener, expected_bytes):
    with listener:
        listener.settimeout(12)
        client, _ = listener.accept()
        with client:
            client.settimeout(12)
            for expected in expected_bytes:
                data = client.recv(1)
                if data != bytes([expected]):
                    raise AssertionError(f"expected {expected:02x}, received {data!r}")
                client.sendall(bytes([expected ^ 0xff]))


def run(emulator, rom, stock_driver, serial_driver, image, flags):
    listeners = []
    serial = "-serialcard" in flags
    payloads = [[slot] for slot in range(4)]
    if serial:
        payloads.append([0x5a, 0xa5])
    try:
        for _ in payloads:
            listener = socket.socket()
            listeners.append(listener)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
        ports = [listener.getsockname()[1] for listener in listeners]
        with socket.socket() as unused:  # a port nobody listens on: connects are refused
            unused.bind(("127.0.0.1", 0))
            refused_port = unused.getsockname()[1]
        guest = image.replace(b"LOWS", bytes(port & 0xff for port in ports[:4]))
        guest = guest.replace(b"HIGH", bytes(port >> 8 for port in ports[:4]))
        guest = guest.replace(b"RP", refused_port.to_bytes(2, "little"))
        guest = guest.replace(b"SERIAL", bytes([serial]) + b"ERIAL")
        if serial:
            guest = guest.replace(b":00000", f":{ports[4]:05}".encode())
        commands = ["RAM 02"]
        for base, binary in [(0xa000, stock_driver), (0x800, guest), (0x8000, serial_driver)]:
            commands.extend(f"STM {base + i:04X} {byte:02X}" for i, byte in enumerate(binary))
        commands.append("RUN 0800")
        with ThreadPoolExecutor(max_workers=len(payloads)) as pool:
            fixtures = [pool.submit(serve, listener, payload) for listener, payload in zip(listeners, payloads)]
            result = subprocess.run(
                [emulator, "-rom", rom, *flags, "-testbench", "-echo", "raw", "-sound", "none", "-warp"],
                input="\n".join(commands) + "\n", capture_output=True, encoding="latin1",
                env=dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy"), timeout=15,
            )
            if result.returncode or "CALYPSO PASS" not in result.stdout:
                raise AssertionError((result.stdout + result.stderr)[-1500:])
            for fixture in fixtures:
                fixture.result()
        print("PASS", " ".join(flags))
    finally:
        for listener in listeners:
            listener.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--emulator", required=True, type=Path)
    parser.add_argument("--rom", required=True, type=Path)
    parser.add_argument("--net-bin", required=True, type=Path)
    parser.add_argument("--assembler", default="64tass")
    parser.add_argument("--x16net", type=Path,
                        default=Path(__file__).resolve().parents[1] / "demos/x16net/x16net.bin")
    args = parser.parse_args()
    stock_driver = args.net_bin.read_bytes()
    if hashlib.sha256(stock_driver).hexdigest() != NET_BIN_SHA256:
        raise SystemExit("expected stock Calypso NET.BIN from x16-esp-fw release 9")

    with TemporaryDirectory() as tmp:
        guest = Path(tmp) / "guest.bin"
        subprocess.run([args.assembler, "-q", "-a", "-B", "--nostart", "-o", guest,
                        Path(__file__).with_name("calypso_guest.asm")], check=True)
        image = guest.read_bytes()
    if any(image.count(marker) != 1 for marker in (b"LOWS", b"HIGH", b"RP")):
        raise AssertionError("guest port markers missing or ambiguous")
    for flags in [("-calypsocard",), ("-serialcard", "-calypsocard"), ("-calypsocard", "-serialcard")]:
        run(args.emulator.resolve(), args.rom.resolve(), stock_driver, args.x16net.read_bytes(), image, flags)


if __name__ == "__main__":
    main()
