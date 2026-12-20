#!/usr/bin/env python3
"""Fetch hash-pinned public runtime releases; stage only the required binaries."""
import argparse, gzip, hashlib, io, shutil, tarfile, urllib.request, zipfile
from pathlib import Path
HERE=Path(__file__).resolve().parent
def get(url, expected):
    print("Fetching",url,flush=True)
    with urllib.request.urlopen(url,timeout=120) as f: data=f.read()
    if hashlib.sha256(data).hexdigest()!=expected: raise ValueError("Checksum mismatch: "+url)
    return data
def exact(entries,name):
    matches=[x for x in entries if x.rsplit("/",1)[-1]==name]
    if len(matches)!=1: raise ValueError(f"Expected one {name}: {matches}")
    return matches[0]
def main():
    p=argparse.ArgumentParser();p.add_argument("stage",type=Path);p.add_argument("sdk",type=Path);a=p.parse_args()
    stage=a.stage.resolve();sdk=a.sdk.resolve();stage.mkdir(parents=True,exist_ok=True);sdk.mkdir(parents=True,exist_ok=True)
    nd="https://nodejs.org/dist/v22.23.4/"
    with zipfile.ZipFile(io.BytesIO(get(nd+"node-v22.23.4-win-x64.zip","cbc74b5e0982c9dbb41525fd8fb5dcd32fbee237863f7829072f4639a1ce5f20"))) as z:
        for name,dest in [("node.exe","node.exe"),("LICENSE","LICENSE-Node.txt")]:
            # Select top-level license, not npm dependency licenses.
            path="node-v22.23.4-win-x64/"+name
            (stage/dest).write_bytes(z.read(path))
    (sdk/"node.lib").write_bytes(get(nd+"win-x64/node.lib","c243185f2347870cadb637c909bf123fc703dc65dbfa769b17ec45a4b661d782"))
    with tarfile.open(fileobj=io.BytesIO(get(nd+"node-v22.23.4-headers.tar.gz","dc4028dc105e27e5295119dd9da076fca71d5216113e097813f0fb30f59241a5")),mode="r:gz") as t:
        for m in t.getmembers():
            if m.isfile() and "/include/node/" in m.name:
                rel=m.name.split("/include/node/",1)[1]
                dst=sdk/"include"/rel
                dst.parent.mkdir(parents=True,exist_ok=True);dst.write_bytes(t.extractfile(m).read())
    ep="https://github.com/espressif/esp-emulator/releases/download/"
    with tarfile.open(fileobj=io.BytesIO(get(ep+"v1.6.0/esp-emu-1.6.0-wasm.tar.gz","781d255ed43d25341c14ee420b4c8ee2d0d80e7c4a7a2287e4abdbd0567e568b")),mode="r:gz") as t:
        names=[m.name for m in t.getmembers() if m.isfile() and "/www/pkg/" in m.name]
        for name,dest in [("esp_emu.js","esp_emu.js"),("esp_emu_bg.wasm","esp_emu_bg.wasm"),("package.json","package.json"),("LICENSE","LICENSE-ESP-WASM.txt")]:
            (stage/dest).write_bytes(t.extractfile(exact(names,name)).read())
    with zipfile.ZipFile(io.BytesIO(get(ep+"relay-v2.1.0/esp-emu-relay-2.1.0-x86_64-pc-windows-gnu.zip","096d68dd93898b7424734d7c6f53e1928363d7f99fab5d9b49c4f8ee8e39912d"))) as z:
        for name,dest in [("esp-emu-relay.exe","esp-emu-relay.exe"),("LICENSE","LICENSE-Relay.txt")]:
            (stage/dest).write_bytes(z.read(exact(z.namelist(),name)))
    image=gzip.decompress((HERE/"firmware.bin.gz").read_bytes())
    assert hashlib.sha256(image).hexdigest()=="2c3f2f53b2a774264d8a1e1153892ac400752106525152b357c37728bbe270cd"
    (stage/"firmware.bin").write_bytes(image)
    for n in ["firmware_session.mjs","wasm_firmware_bridge.mjs","assemble_meatloaf_candidate.py","probe_meatloaf_firmware.py"]:
        shutil.copy2(HERE.parent.parent/"tools"/n,stage/n)
    for n in ["README.md","LICENSE-Meatloaf.txt","meatloaf-fast-serial.patch","sdkconfig.lolin-s3-pro"]:
        shutil.copy2(HERE/n,stage/n)
    shutil.copy2(HERE.parent.parent/"LICENSE",stage/"LICENSE-X16.txt")
    print("Pinned Windows firmware runtime assets staged",flush=True)
if __name__=="__main__": main()
