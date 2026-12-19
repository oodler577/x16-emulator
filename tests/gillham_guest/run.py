import os, pathlib, shutil, subprocess, sys, time
root=pathlib.Path(__file__).resolve().parent
build=pathlib.Path(sys.argv[1]).resolve()
exe=build/("x16emu.exe" if os.name=="nt" else "x16emu")
rows=[
 ("calypso", ["-calypsocard"], "calypso", None),
 ("serial", ["-serialcard"], "serial", None),
 ("netzi", ["-serialcard"], "netzi", "NETZI.BIN $9FE0"),
 ("both-calypso", ["-serialcard","-calypsocard"], "calypso", "NET.BIN"),
 ("both-netzi", ["-calypsocard","-serialcard"], "netzi", "NETZI.BIN $9FE0"),
]
failures=[]
for label,flags,prg,config in rows:
    work=build/"guest-evidence"/label
    work.mkdir(parents=True,exist_ok=True)
    if "-calypsocard" in flags:
        shutil.copyfile(build/"calypso-net.bin",work/"NET.BIN")
    if prg=="netzi":
        shutil.copyfile(root/"NETZI.BIN",work/"NETZI.BIN")
    if config:
        (work/"NET.CFG").write_text(config+"\n")
    with (work/"server.log").open("w") as sf, (work/"emu.log").open("w") as ef:
        server=subprocess.Popen([sys.executable,"-u",str(root/"nettestd.py"),"--host","127.0.0.1","--port","46217","--exit-on-done","--timeout","240"],stdout=sf,stderr=subprocess.STDOUT)
        try:
            time.sleep(0.75)
            if server.poll() is not None: raise RuntimeError("fixture startup failed")
            emulator=subprocess.Popen([str(exe),"-rom",str(build/"test-rom.bin"),*flags,"-prg",str(root/(prg+".prg")),"-run","-echo","raw","-sound","none","-fsroot",str(work)],cwd=work,stdout=ef,stderr=subprocess.STDOUT,env=dict(os.environ,SDL_VIDEODRIVER="dummy",SDL_AUDIODRIVER="dummy"))
            try:
                rc=server.wait(timeout=250)
            finally:
                if emulator.poll() is None: emulator.terminate()
                emulator.wait(timeout=10)
            if rc: failures.append((label,rc))
        except Exception as exc:
            failures.append((label,str(exc)))
        finally:
            if server.poll() is None: server.terminate(); server.wait(timeout=10)
    print(label, "server:", (work/"server.log").read_text(errors="replace").splitlines()[-4:],flush=True)
    print(label, "guest:", (work/"emu.log").read_text(errors="replace").splitlines()[-6:],flush=True)
print("Failures:", failures, flush=True)
sys.exit(bool(failures))
