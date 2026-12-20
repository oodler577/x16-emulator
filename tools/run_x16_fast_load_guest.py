#!/usr/bin/env python3
"""Actual guest OPEN (standard IEC) + SRQ/DATA shifted file stream.

Guest writes received bytes to unbanked RAM; isolated addon captures exactly
that fixed diagnostic region after the BASIC completion marker. Never run
the C64 PRG or silently fall back to slow data bytes.
"""
import argparse
import hashlib
import os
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
    p.add_argument("--operation",required=True,choices=("directory","prg"))
    p.add_argument("--reference",type=Path)
    a=p.parse_args()
    if a.operation=="prg" and not a.reference:p.error("PRG requires --reference")
    a.output.mkdir()
    here=Path(__file__).resolve()
    with tempfile.TemporaryDirectory(prefix="x16-fast-load-") as td:
        work=Path(td)
        obj=work/"fast.o"; binary=work/"fast.bin"
        kind=1 if a.operation=="directory" else 2
        subprocess.run(["ca65","-D",f"MHZ={a.mhz}","-D",f"FILE_KIND={kind}",
            str(here.parent.parent/"tests/iec_fast_load_guest.s"),"-o",str(obj)],check=True)
        subprocess.run(["ld65","-t","none","-S","0x8000","-o",str(binary),str(obj)],check=True)
        code=binary.read_bytes()
        if len(code)>0x3f0: raise ValueError("Guest overlaps result area")
        bas=work/"fast.bas"
        lines=[f"10 FOR I=0 TO {len(code)-1}:READ B:POKE 32768+I,B:NEXT",
               '20 SYS32768:PRINT "FAST-LOAD-";"DONE":END']
        for off in range(0,len(code),12):
            lines.append(f"{100+off} DATA "+",".join(map(str,code[off:off+12])))
        bas.write_text("\n".join(lines)+"\nRUN\n",encoding="ascii")
        flash=work/"flash.bin"; prepare(a.image,flash)
        rom=a.rom
        if a.mhz==2:
            rom=work/"calibrated.bin"; retime(a.rom,rom)
        env=dict(os.environ,SDL_VIDEODRIVER="dummy",SDL_AUDIODRIVER="dummy",
                 X16_RESEARCH_BURST="1",X16_RESEARCH_SETTLE="1")
        env.pop("X16_RESEARCH_RELAY_URL",None)
        with (a.output/"guest.log").open("xb") as out,(a.output/"firmware.log").open("xb") as fw:
            subprocess.run(["node",str(here.with_name("wasm_firmware_bridge.mjs")),str(a.wasm_module),str(flash),
                str(a.output/"bridge.tsv"),str(a.node_addon),str(rom),str(a.mhz),str(bas),"FAST-LOAD-DONE"],
                cwd=work,env=env,stdout=out,stderr=fw,check=True,timeout=240)
    raw=(a.output/"fast-payload.bin").read_bytes()
    error=raw[0]; length=int.from_bytes(raw[1:3],"little"); data=raw[3:]
    if error or length!=len(data):
        raise AssertionError(f"Fast read error {error}; {length} declared / {len(data)} captured bytes")
    lines=(a.output/"bridge.tsv").read_text().splitlines()
    host_srq=[x.split("\t") for x in lines if "\thost\t7\t" in x]
    if (len(host_srq)!=16 or [int(x[3]) for x in host_srq]!=[0,1]*8 or
        any(int(b[0])-int(a[0])!=5000 for a,b in zip(host_srq,host_srq[1:]))):
        raise AssertionError("Incorrect guest preamble")
    firmware_srq=[x.split("\t") for x in lines if "\tfirmware\t7\t" in x]
    if (len(firmware_srq)!=16*length or
        [int(x[3]) for x in firmware_srq]!=[0,1]*8*length):
        raise AssertionError(f"Expected genuine eight clocks per byte; {len(firmware_srq)} firmware edges for {length} bytes")
    if a.operation=="prg":
        expected=a.reference.read_bytes()
        if data!=expected: raise AssertionError(f"PRG differs: {length} vs {len(expected)} bytes")
        print(f"Actual fast guest PRG at {a.mhz} MHz: {length} exact bytes, SHA-256 {hashlib.sha256(data).hexdigest()}")
    else:
        if len(data)<12 or data[-2:]!=b"\0\0" or data[:2]==b"\0\0":
            raise AssertionError("Incomplete BASIC directory")
        offset=2; records=[]
        while offset<len(data)-2:
            if offset+4>len(data) or data[offset:offset+2]==b"\0\0":
                raise AssertionError(f"Malformed directory at {offset}")
            end=data.index(0,offset+4)
            records.append(data[offset+4:end])
            offset=end+1
        if offset!=len(data)-2 or len(records)<10 or b"WEDGE" not in data.upper() or b"MBYTES FREE." not in data.upper():
            raise AssertionError(f"Directory incomplete or unexpected: {records}")
        print(f"Actual fast guest root directory at {a.mhz} MHz: {length} bytes, {len(records)} records")
    print(f"Verified {len(firmware_srq)} firmware SRQ edges; guest RAM payload capture validated")
if __name__=="__main__":
    main()
