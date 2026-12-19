#!/usr/bin/env python3
"""Launch the real X16 terminal and reach a loopback PETSCII server."""
import argparse
import shutil
import socket
import tempfile
import threading
from pathlib import Path
from test_iec_drive import run

def main():
    p=argparse.ArgumentParser()
    for n in ("emulator","rom"):
        p.add_argument("--"+n,required=True,type=lambda v:str(Path(v).resolve()))
    p.add_argument("--guest",type=Path,default=Path(__file__).resolve().parent.parent/"demos/meatloaf/PTERM-X16.PRG")
    a=p.parse_args()
    for mhz in ("2","8"):
        for srq in (False,True):
            with tempfile.TemporaryDirectory() as tmp, socket.socket() as server:
                work=Path(tmp)
                shutil.copyfile(a.guest,work/"PTERM-X16.PRG")
                server.bind(("127.0.0.1",0))
                server.listen(1)
                server.settimeout(25)
                def fixture():
                    try:
                        conn,_=server.accept()
                        with conn: conn.sendall(b"PTERM-WELCOME\r")
                    except OSError:
                        pass
                thread=threading.Thread(target=fixture,daemon=True)
                thread.start()
                opts=["-mhz",mhz,"-meatloaf","-meatloaf-network"]
                if srq: opts.append("-iec-srq")
                run(a,work,opts,
                    f'LOAD"PTERM-X16.PRG",8\nRUN\nTCP://127.0.0.1:{server.getsockname()[1]}\n',
                    [b"PTERM-WELCOME"])
                thread.join(1)
                print(f"ok - {mhz} MHz X16 terminal loopback receive, SRQ={srq}",flush=True)
if __name__=="__main__":
    main()
