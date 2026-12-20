#!/usr/bin/env python3
"""Create an isolated S3 Pro flash image from a local PIO build.

Keep the pinned official image's factory data, update image and partition
geometry. Only install local bootloader/application binaries after comparing
the actual partition table entries. Never modify the original ZIP or flash.
"""
import argparse
import json
import struct
import zipfile
from pathlib import Path
from probe_meatloaf_firmware import FLASH_SIZE

def partition_table(raw):
    entries=[]
    for off in range(0,len(raw)-31,32):
        magic,typ,sub,start,size,label,flags=struct.unpack_from("<HBBII16sI",raw,off)
        if magic != 0x50aa:
            break
        entries.append((typ,sub,start,size,label.rstrip(b"\0"),flags))
    if not entries:
        raise ValueError("Partition table has no entries")
    return entries

def find(build,names):
    for name in names:
        p=build/name
        if p.is_file():
            return p.read_bytes()
    raise FileNotFoundError(f"None of {names} in {build}")

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ("original","build","output"):
        p.add_argument("--"+arg,required=True,type=Path)
    a=p.parse_args()
    with zipfile.ZipFile(a.original) as z:
        manifest=json.loads(z.read("release.json"))
        image=bytearray(b"\xff")*FLASH_SIZE
        original={}
        for item in manifest["files"]:
            start=int(item["offset"],16)
            data=z.read(item["filename"])
            if start+len(data)>FLASH_SIZE: raise ValueError("Partition overflow")
            image[start:start+len(data)]=data
            original[start]=data
        table=partition_table(original[0x8000])
        candidate=find(a.build,["partitions.bin","partition_table/partition-table.bin"])
        if partition_table(candidate)!=table:
            raise ValueError("Local and official partition geometry differ; no image written")
        apps=[item for item in table if item[0]==0 and item[2]==0x10000]
        if len(apps)!=1: raise ValueError("No unique app partition at 0x10000")
        app=find(a.build,["firmware.bin","Meatloaf.bin"])
        boot=find(a.build,["bootloader.bin","bootloader/bootloader.bin"])
        if (len(app)>apps[0][3] or len(boot)>0x8000 or
            app[0]!=0xe9 or boot[0]!=0xe9): raise ValueError("Invalid ESP image dimensions")
        image[:0x8000]=b"\xff"*0x8000
        image[:len(boot)]=boot
        start,size=apps[0][2:4]
        image[start:start+size]=b"\xff"*size
        image[start:start+len(app)]=app
        with a.output.open("xb") as out: out.write(image)
        print(f"Candidate image built: application={len(app)} bytes, bootloader={len(boot)} bytes, verified partition geometry")
if __name__=="__main__":
    main()
