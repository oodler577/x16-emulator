"""Reproduce the user's exact public short-code and HTTP LOAD commands
against the published native overlay, outside any MSYS2 environment. Do not RUN."""
from pathlib import Path
import argparse, hashlib, io, os, subprocess, tempfile, time, urllib.request, zipfile
parser=argparse.ArgumentParser();parser.add_argument("--candidate",type=Path,required=True);args=parser.parse_args()
def fetch(url,sha):
    data=urllib.request.urlopen(url,timeout=45).read()
    assert hashlib.sha256(data).hexdigest()==sha
    return zipfile.ZipFile(io.BytesIO(data))
out=Path("native-live-evidence").resolve()
out.mkdir()
with tempfile.TemporaryDirectory(prefix="native-live-") as td:
    root=Path(td)
    exe=args.candidate.resolve()
    assert exe.is_file() and (exe.parent/"curl-ca-bundle.crt").is_file()
    rom=root/"rom.bin"
    rom.write_bytes(fetch("https://github.com/X16Community/x16-emulator/releases/download/r49/x16emu_linux-x86_64-r49.zip","efb2d4ad36ae4244370004891aa67bdf85d2ec01b42b7f12f97b48b62aff009d").read("rom.bin"))
    env=dict(os.environ,SDL_VIDEODRIVER="dummy",SDL_AUDIODRIVER="dummy")
    for name in ("X16EMU_MEATLOAF_RESOLVER","CURL_CA_BUNDLE","SSL_CERT_FILE","SSL_CERT_DIR","X16_SERIAL_CA_FILE"):
        env.pop(name,None)
    env["PATH"]=str(Path(os.environ["SystemRoot"])/"System32")+os.pathsep+os.environ["SystemRoot"]
    failures=[]
    for mhz in (2,8):
        for name,url in (("http","HTTP://X16FILES.COM/ML/RNBWTEXT.PRG"),("https","HTTPS://X16FILES.COM/ML/RNBWTEXT.PRG"),("ml","ML:X16RAINBOWTEXT")):
            d=root/f"run-{mhz}-{name}";d.mkdir()
            script=d/"test.bas";script.write_bytes(f'LOAD"{url}",10\nPRINT"TEST-";"DONE"\n'.encode())
            log=out/f"{mhz}-{name}.log"
            with log.open("wb") as f:
                p=subprocess.Popen([str(exe),"-rom",str(rom),"-mhz",str(mhz),"-warp","-echo","raw","-sound","none","-bas",str(script),"-meatloaf"],cwd=d,env=env,stdout=f,stderr=subprocess.STDOUT)
                try:
                    until=time.monotonic()+35
                    while p.poll() is None and time.monotonic()<until and b"TEST-DONE" not in log.read_bytes():
                        time.sleep(.05)
                finally:
                    if p.poll() is None:p.kill()
                    p.wait()
            s=log.read_bytes()
            passed=b"LOADING FROM" in s and b"TEST-DONE" in s and b"ERROR" not in s
            print(mhz,name,"PASS" if passed else "FAIL",repr(s[-600:]))
            if not passed:failures.append((mhz,name))
    # Mirror the launcher's read-only Hello World startup mount, then load
    # an absolute URL and a short code in the SAME session.
    for mhz in (2,8):
        d=root/f"mounted-{mhz}";d.mkdir()
        script=d/"test.bas"
        script.write_bytes(b'LOAD"$",10\nPRINT"HELLO-";"LOAD"\nLOAD"HTTP://X16FILES.COM/ML/RNBWTEXT.PRG",10\nPRINT"HTTP-";"LOAD"\nLOAD"ML:X16RAINBOWTEXT",10\nPRINT"ML-";"LOAD"\n')
        log=out/f"mounted-{mhz}.log"
        with log.open("wb") as f:
            p=subprocess.Popen([str(exe),"-rom",str(rom),"-mhz",str(mhz),"-warp","-echo","raw","-sound","none","-bas",str(script),"-meatloaf","-meatloaf-url","http://89.40.31.51/cgi-bin/x16/meatloaf/conference.cgi/HELLO.PRG"],cwd=d,env=env,stdout=f,stderr=subprocess.STDOUT)
            try:
                until=time.monotonic()+50
                while p.poll() is None and time.monotonic()<until and b"ML-LOAD" not in log.read_bytes():time.sleep(.05)
            finally:
                if p.poll() is None:p.kill()
                p.wait()
        s=log.read_bytes()
        passed=s.count(b"LOADING FROM")==3 and b"ML-LOAD" in s and b"ERROR" not in s
        print(mhz,"mounted","PASS" if passed else "FAIL",repr(s[-900:]))
        if not passed:failures.append((mhz,"mounted"))
    if failures:raise SystemExit(f"Failures: {failures}")
