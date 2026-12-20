#!/usr/bin/env python3
"""Compile a private R49 fast status guest and test against a real flash.

A successful status includes negotiated, eight-edge MSB-first transfers
through the real VIA shift registers. Failure is not silently downgraded to
standard serial. Stock-firmware negative control is explicitly separate.
"""
import argparse
import os
import re
import subprocess
import tempfile
from pathlib import Path
from probe_meatloaf_firmware import prepare
from retime_r49_iec import retime

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ("image","rom","wasm-module","node-addon","output"):
        p.add_argument("--"+arg,required=True,type=lambda x:Path(x).resolve())
    p.add_argument("--mhz",required=True,type=int,choices=(2,8))
    p.add_argument("--negative-control",action="store_true")
    a=p.parse_args()
    a.output.mkdir()
    here=Path(__file__).resolve()
    with tempfile.TemporaryDirectory(prefix="x16-fast-guest-") as td:
        work=Path(td)
        obj=work/"fast.o"; binary=work/"fast.bin"
        subprocess.run(["ca65","-D",f"MHZ={a.mhz}",str(here.parent.parent/"tests/iec_fast_status_guest.s"),"-o",str(obj)],check=True)
        subprocess.run(["ld65","-t","none","-S","0x8000","-o",str(binary),str(obj)],check=True)
        code=binary.read_bytes()
        if len(code)>0x3f0: raise ValueError("Guest overlaps result area")
        bas=work/"fast.bas"
        lines=[f"10 FOR I=0 TO {len(code)-1}:READ B:POKE 32768+I,B:NEXT",
               '20 SYS32768:PRINT "FAST-RESULT:";PEEK(33776);PEEK(33777)',
               '30 PRINT "FAST-BYTES:"',
               '40 IF PEEK(33777)>0 THEN FOR I=0 TO PEEK(33777)-1:PRINT PEEK(33792+I);:NEXT',
               '50 PRINT:PRINT "FAST-GUEST-";"DONE":END']
        for off in range(0,len(code),12):
            lines.append(f"{100+off} DATA "+",".join(map(str,code[off:off+12])))
        bas.write_text("\n".join(lines)+"\nRUN\n",encoding="ascii")
        flash=work/"flash.bin"; prepare(a.image,flash)
        rom=a.rom
        if a.mhz==2:
            rom=work/"calibrated.bin"; retime(a.rom,rom)
        env=dict(os.environ,SDL_VIDEODRIVER="dummy",SDL_AUDIODRIVER="dummy",X16_RESEARCH_BURST="1",X16_RESEARCH_SETTLE="1")
        env.pop("X16_RESEARCH_RELAY_URL",None)
        with (a.output/"guest.log").open("xb") as out,(a.output/"firmware.log").open("xb") as fw:
            subprocess.run(["node",str(here.with_name("wasm_firmware_bridge.mjs")),str(a.wasm_module),str(flash),
                str(a.output/"bridge.tsv"),str(a.node_addon),str(rom),str(a.mhz),str(bas),"FAST-GUEST-DONE"],
                cwd=work,env=env,stdout=out,stderr=fw,check=True,timeout=160)
        raw=(a.output/"guest.log").read_bytes().replace(b"\x1d", b" ")
        match=re.search(rb"FAST-RESULT:\s*(\d+)\s+(\d+).*?FAST-BYTES:(.*?)FAST-GUEST-DONE",raw,re.S)
        if not match: raise AssertionError("Guest result missing")
        error,length=map(int,match.groups()[:2])
        values=bytes(map(int,re.findall(rb"\d+",match[3])))
        if len(values)!=length: raise AssertionError(f"Incomplete guest bytes: {length}, {len(values)}")
        lines=(a.output/"bridge.tsv").read_text().splitlines()
        host_srq=[x.split("\t") for x in lines if "\thost\t7\t" in x]
        firmware_srq=[x for x in lines if "\tfirmware\t7\t" in x]
        if (len(host_srq)!=16 or [int(x[3]) for x in host_srq]!=[0,1]*8 or
            any(int(b[0])-int(a[0])!=5000 for a,b in zip(host_srq,host_srq[1:]))):
            raise AssertionError("Guest did not send an exact eight-clock 5us SRQ preamble")
        if a.negative_control:
            if error!=4 or length!=0 or firmware_srq:
                raise AssertionError(f"Unexpected negative result: {error} {values!r}")
            print("Unmodified firmware refused fast transfer: expected shift timeout, no fabricated bytes")
            return
        if error or not re.fullmatch(rb"[0-9]{2},[^,]+,[0-9]{2},[0-9]{2}\r",values):
            raise AssertionError(f"Fast guest failed: code={error}, payload={values!r}")
        if len(firmware_srq)!=16*length:
            raise AssertionError(f"Expected eight firmware clocks/byte: {len(firmware_srq)}")
        print(f"Actual fast status at {a.mhz} MHz: {values!r}, {len(firmware_srq)} firmware SRQ edges")
if __name__=="__main__":
    main()
