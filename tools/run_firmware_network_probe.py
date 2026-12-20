#!/usr/bin/env python3
"""Run a bounded, scoped network test of the actual Meatloaf firmware.

The relay is an explicit dependency; no credentials, downloads or installs
are performed. X16DEMO64 uses two public hosts and read-only IEC commands.
Terminal test is loopback only, with one allowed fixture port.
"""
import argparse
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
from urllib.request import urlopen

from run_x16_firmware_probe import stop


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--relay", type=Path, required=True)
    p.add_argument("--mode", choices=("ml-directory","ml-fast-directory","terminal"), required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--timeout", type=int, default=180)
    for name in ("wasm-module", "node-addon", "image", "x16emu", "rom"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--mhz", type=int, choices=(2, 8), default=8)
    a = p.parse_args()
    if not 1 <= a.timeout <= 600:
        p.error("Use a finite timeout between 1 and 600 seconds")
    a.output = a.output.resolve()
    a.output.mkdir()
    probe = a.output / "probe"
    token = secrets.token_urlsafe(24)
    # Reserve a random local port, then hand it to the official relay.
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        relay_port = reservation.getsockname()[1]
    cmd = [str(a.relay.resolve()), "--bind", "127.0.0.1", "--port", str(relay_port),
           "--token", token, "--max-flow-time", str(a.timeout), "--max-connections", "8"]
    args = ["--ml-directory"]
    listener = thread = relay = child = None
    fixture_log = a.output / "fixture.log"
    fixture_events = []
    try:
        if a.mode == "terminal":
            listener = socket.socket()
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(a.timeout)
            port = listener.getsockname()[1]
            cmd += ["--allow-private", "--allow-port", str(port)]
            args = ["--terminal-fixture", str(port)]

            def fixture():
                try:
                    conn, address = listener.accept()
                    with conn:
                        fixture_events.append("TCP FIXTURE CONNECT")
                        time.sleep(1)
                        conn.sendall(b"PTERM-WELCOME\r")
                        fixture_events.append("TCP FIXTURE SENT")
                        conn.settimeout(a.timeout)
                        try:
                            while conn.recv(1024):
                                pass  # keep connection open until guest disconnects
                        except OSError:
                            pass
                except OSError as e:
                    fixture_events.append(f"Fixture stopped: {e}")

            thread = threading.Thread(target=fixture, daemon=True)
            thread.start()
        else:
            cmd += ["--allow-host", "api.meatloaf.cc", "--allow-host", "x16files.com",
                    "--allow-port", "80", "--allow-port", "443"]
        relay_log = a.output / "relay.log"
        with relay_log.open("xb") as log:
            relay = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
            for _ in range(40):
                if relay.poll() is not None:
                    raise RuntimeError("Relay failed to start")
                try:
                    with urlopen(f"http://127.0.0.1:{relay_port}/version", timeout=.25) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(.1)
            else:
                raise RuntimeError("Relay readiness check timed out")
            env = dict(os.environ, X16_RESEARCH_RELAY_URL=f"ws://127.0.0.1:{relay_port}/?token={token}")
            if a.mode == "ml-fast-directory":
                command = [sys.executable, str(Path(__file__).with_name("run_x16_fast_load_guest.py")),
                           "--output",str(probe),"--mhz",str(a.mhz),"--operation","directory","--ml-directory"]
                flags = ("wasm-module","node-addon","image","rom")
                args = ["--compiled-guest",str(Path(__file__).resolve().parent.parent / "packaging" / "firmware-preview" / f"guest-{a.mhz}-1.bin")]
            else:
                command = [sys.executable, str(Path(__file__).with_name("run_x16_firmware_probe.py")),
                           "--output", str(probe), "--mhz", str(a.mhz), "--timeout", str(a.timeout)]
                flags = ("wasm-module", "node-addon", "image", "x16emu", "rom")
            for flag in flags:
                command.extend(("--" + flag, str(getattr(a, flag.replace("-", "_")).resolve())))
            child = subprocess.Popen(command + args, env=env, start_new_session=os.name!="nt")
            if child.wait(a.timeout + 15) != 0:
                raise RuntimeError("Original firmware probe failed; inspect probe logs")
            if listener and "TCP FIXTURE SENT" not in fixture_events:
                raise RuntimeError("Fixture did not send the terminal payload")
    finally:
        if child and child.poll() is None:
            # The supervised probe owns a Node child; stop its private process
            # group too on wrapper cancellation, rather than orphaning it.
            try:
                if os.name=="nt":
                    subprocess.run(["taskkill","/PID",str(child.pid),"/T","/F"],check=False,capture_output=True)
                    child.wait(5)
                else:
                    os.killpg(child.pid, signal.SIGTERM)
                child.wait(5)
            except ProcessLookupError:
                pass
            except subprocess.TimeoutExpired:
                if os.name=="nt":
                    child.kill()
                else:
                    os.killpg(child.pid, signal.SIGKILL)
                child.wait(5)
        stop(relay)
        if listener:
            listener.close()
        if thread:
            thread.join(1)
            fixture_log.write_text("\n".join(fixture_events) + "\n", encoding="utf-8")
        # Ephemeral relay credentials must not be in the retained evidence.
        if (a.output / "relay.log").exists():
            log = a.output / "relay.log"
            log.write_bytes(log.read_bytes().replace(token.encode(), b"[redacted]"))


if __name__ == "__main__":
    main()
