#!/usr/bin/env python3
"""Native IEC Meatloaf compatibility tests with stock R49 and loopback HTTP."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
from test_iec_drive import marker, run


def main():
    parser = argparse.ArgumentParser()
    for name in ("emulator", "rom"):
        parser.add_argument("--" + name, required=True, type=lambda val: str(Path(val).resolve()))
    a = parser.parse_args()
    data = marker("MEATLOAF-MARKER")
    remote = marker("HTTP-PRG-MARKER")
    directory = marker("DIRECTORY-FIXTURE")
    now = marker("SERVER-TIME-FIXTURE")
    hello = marker("FOLLOWUP-HELLO-FIXTURE")
    comma = marker("COMMA-URL-FIXTURE")
    requests = []
    aliases = {"example": "/archive", "demoprg": "/hello.prg", "$": "/archive"}

    class Handler(BaseHTTPRequestHandler):
        def handle_request(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            requests.append((self.command, self.path.lower(), body, self.headers.get("Content-Type")))
            if self.path.startswith("/resolve?"):
                code = self.path.split("?", 1)[1].split("&", 1)[0]
                assert self.headers.get("User-Agent", "").startswith("MEATLOAF/")
                target = aliases.get(code)
                self.send_response(302 if target else 404)
                if target:
                    self.send_header("Location", target)
                self.end_headers()
                return
            routes = {
                "/conference.cgi": directory,
                "/conference.cgi/now.prg": now,
                "/conference.cgi/hello.prg": hello,
                "/ml/l,.php": comma,
            }
            result = routes.get(self.path.lower())
            if result is None:
                result = remote if self.path.lower() in ("/hello.prg", "/archive/hello.prg", "/archive/sub/hello.prg", "/archive") else b"abc123"
            self.send_response(200)
            self.send_header("Content-Length", str(len(result)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(result)
        do_GET = do_POST = do_PUT = do_HEAD = handle_request

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"HTTP://127.0.0.1:{server.server_port}"
    old_resolver = os.environ.get("X16EMU_MEATLOAF_RESOLVER")
    os.environ["X16EMU_MEATLOAF_RESOLVER"] = url.lower()+"/resolve?"
    try:
        with tempfile.TemporaryDirectory(prefix="x16-meatloaf-") as td:
            work = Path(td)
            (work / "hello.prg").write_bytes(data)
            for mhz in ("2", "8"):
                opts = ["-mhz", mhz, "-meatloaf", "-meatloaf-root", str(work),
                        "-serialcard", "-calypsocard"]
                (work / "copy.prg").unlink(missing_ok=True)
                run(a, work, opts, 'LOAD"HELLO.PRG",10\nRUN\nSAVE"COPY.PRG",10\nPRINT "LOCAL-DONE"\n',
                    [b"MEATLOAF-MARKER", b"LOCAL-DONE"])
                assert (work / "copy.prg").read_bytes() == data
                print(f"ok - {mhz} MHz native IEC local LOAD/SAVE exact PRG", flush=True)
                run(a, work, opts, f'LOAD"{url}/HELLO.PRG",10\nRUN\n', [b"HTTP-PRG-MARKER"])
                run(a, work, opts, f'LOAD"HELLO.PRG",10\nSAVE"{url}/SAVE",10\nPRINT "POST-DONE"\n', [b"POST-DONE"])
                assert ("POST", "/save", data, "application/octet-stream") in requests
                print(f"ok - {mhz} MHz HTTP LOAD and raw SAVE POST", flush=True)
                run(a, work, opts, 'LOAD"ML:DEMOPRG",10\nRUN\n', [b"HTTP-PRG-MARKER"])
                run(a, work, opts, 'LOAD"ML:EXAMPLE/HELLO.PRG",10\nRUN\n', [b"HTTP-PRG-MARKER"])
                run(a, work, opts, 'OPEN15,10,15,"CD:ML:EXAMPLE":CLOSE15\nLOAD"HELLO.PRG",10\nRUN\n', [b"HTTP-PRG-MARKER"])
                run(a, work, opts + ["-meatloaf-url", "ML:EXAMPLE"], 'LOAD"HELLO.PRG",10\nRUN\n', [b"HTTP-PRG-MARKER"])
                run(a, work, opts, 'LOAD"ML:$",10\nRUN\n', [b"HTTP-PRG-MARKER"])
                print(f"ok - {mhz} MHz ML direct, path, CD mount, startup mount and root listing request", flush=True)
                # Reproduce an interactive mounted-disk session. A one-off
                # absolute URL (including a literal comma) or short code must
                # never change the mounted conference directory.
                before = len(requests)
                run(a, work, opts + ["-meatloaf-url", url.lower() + "/conference.cgi"],
                    'LOAD"$",10\nLIST\nLOAD"NOW.PRG",10\nRUN\n'
                    'LOAD"HELLO.PRG",10\nRUN\n'
                    f'LOAD"{url}/ML/L,.PHP",10\nRUN\n'
                    'LOAD"ML:DEMOPRG",10\nRUN\n'
                    'LOAD"HELLO.PRG",10\nRUN\nLOAD"$",10\nLIST\nPRINT"SESSION-";"DONE"\n',
                    [b"DIRECTORY-FIXTURE", b"SERVER-TIME-FIXTURE",
                     b"FOLLOWUP-HELLO-FIXTURE", b"COMMA-URL-FIXTURE", b"HTTP-PRG-MARKER",
                     b"SESSION-DONE"])
                paths = [path for method, path, _, _ in requests[before:] if method == "GET"]
                assert paths == ["/conference.cgi", "/conference.cgi/now.prg",
                                 "/conference.cgi/hello.prg", "/ml/l,.php",
                                 "/resolve?demoprg", "/hello.prg",
                                 "/conference.cgi/hello.prg", "/conference.cgi"], paths
                print(f"ok - {mhz} MHz same-session directory, NOW, relative LOAD, comma URL, ML and return to mount", flush=True)
                for method in ("POST", "PUT"):
                    run(a, work, opts,
                        f'10 OPEN 2,10,2,"{url}/API"\n'
                        f'20 PRINT#2,"M {method}":PRINT#2,"H CONTENT-TYPE: APPLICATION/X-WWW-FORM-URLENCODED"\n'
                        '30 PRINT#2,"B NAME=TEST":PRINT#2,"B+ &X=2":PRINT#2,"S":PRINT#2,"STATUS":S$=""\n'
                        '40 GET#2,A$:S$=S$+A$:IF ST=0 THEN 40\n'
                        '50 PRINT "CODE=";S$:PRINT#2,"R-B"\n'
                        '60 GET#2,A$:PRINT ASC(A$+CHR$(0));:IF ST=0 THEN 60\n'
                        '70 PRINT "FULL-DONE":CLOSE 2\nRUN\n',
                        [b"CODE=200", b"97\x1d 98\x1d 99\x1d 49\x1d 50\x1d 51\x1d", b"FULL-DONE"])
                    assert (method, "/api", b"name=test&x=2", "application/x-www-form-urlencoded") in requests
                print(f"ok - {mhz} MHz full-mode POST/PUT body append, status and raw response", flush=True)
            before = len(requests)
            run(a, work, ["-meatloaf", "-meatloaf-root", str(work), "-meatloaf-readonly"],
                f'LOAD"HELLO.PRG",10\nSAVE"{url}/DENIED",10\nPRINT"DENIED-DONE"\n', [b"DENIED-DONE"])
            assert len(requests) == before
            print("ok - read-only blocks simple HTTP writes", flush=True)
            env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
            for options in (["-meatloaf-device", "10"], ["-meatloaf", "-meatloaf-device", "8"],
                            ["-meatloaf", "-serial"]):
                cp = subprocess.run([a.emulator, "-rom", a.rom, *options], env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=8)
                assert cp.returncode != 0, cp.stdout
            print("ok - reject orphan option, HostFS ID collision and legacy serial conflict", flush=True)
    finally:
        server.shutdown()
        if old_resolver is None:
            os.environ.pop("X16EMU_MEATLOAF_RESOLVER", None)
        else:
            os.environ["X16EMU_MEATLOAF_RESOLVER"] = old_resolver


if __name__ == "__main__":
    main()
