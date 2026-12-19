#!/usr/bin/env python3
"""Real R49 IEC network device and opt-in SRQ, using only a loopback fixture."""
import argparse
import socket
from pathlib import Path
import tempfile
import threading
from test_iec_drive import run

def main():
    p = argparse.ArgumentParser()
    for name in ("emulator", "rom"):
        p.add_argument("--" + name, required=True, type=lambda v: str(Path(v).resolve()))
    a = p.parse_args()
    for mhz in ("2", "8"):
        for srq, telnet in ((False, False), (True, False), (True, True)):
            with tempfile.TemporaryDirectory() as tmp, socket.socket() as server:
                work = Path(tmp)
                server.bind(("127.0.0.1", 0))
                server.listen(1)
                server.settimeout(25)
                peer = []
                def fixture():
                    try:
                        conn, _ = server.accept()
                        with conn:
                            conn.settimeout(25)
                            if telnet:
                                conn.sendall(b"\xff\xfb")
                                conn.sendall(b"\x01")
                            conn.sendall(b"MEAT-NET")
                            data = b""
                            expected_len = 6 if telnet else 3
                            while len(data) < expected_len:
                                part = conn.recv(expected_len-len(data))
                                if not part:
                                    break
                                data += part
                            peer.append(data)
                    except OSError as exc:
                        peer.append(str(exc))
                thread = threading.Thread(target=fixture, daemon=True)
                thread.start()
                trace = work / "iec.csv"
                opts = ["-mhz", mhz, "-meatloaf", "-meatloaf-network", "-iec-trace", str(trace)]
                if srq:
                    opts.append("-iec-srq")
                port = server.getsockname()[1]
                protocol = "TELNET" if telnet else "TCP"
                run(a, work, opts,
                    f'10 OPEN2,16,2,"{protocol}://127.0.0.1:{port}"\n'
                    '20 FORI=1TO3000:NEXT:PRINT"IRQ=";PEEK(40717)AND16\n'
                    '30 OPEN15,16,15,"STATUSB,2"\n'
                    '40 GET#15,A$:GET#15,B$:GET#15,C$:GET#15,D$\n'
                    '45 PRINT"STATUS=";ASC(A$+CHR$(0));ASC(B$+CHR$(0));ASC(C$+CHR$(0));ASC(D$+CHR$(0))\n'
                    '50 IF ASC(A$+CHR$(0))=0 THEN CLOSE15:GOTO20\n'
                    '60 CLOSE15:S$=""\n'
                    '70 GET#2,A$:S$=S$+A$:IFST=0THEN70\n'
                    '80 PRINT S$:PRINT#2,"ACK";:CLOSE2:FORI=1TO3000:NEXT\n'
                    '90 PRINT CHR$(79);CHR$(75);CHR$(33)\nRUN\n',
                    [b"MEAT-NET", b"OK!", (b"IRQ= 16" if srq else b"IRQ= 0")])
                thread.join(3)
                assert peer == [b"\xff\xfd\x01ACK" if telnet else b"ACK"], peer
                lines = trace.read_text().splitlines()[1:]
                assert any(line.endswith(",0") for line in lines)==srq
                print(f"ok - {mhz} MHz {protocol} network channel, binary status, payload and SRQ={srq}", flush=True)

if __name__ == "__main__":
    main()
