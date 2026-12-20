// SPDX-License-Identifier: BSD-2-Clause
// Interactive preview, separate from native -meatloaf. One private flash
// instance per process, one loopback relay per network-enabled session.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import net from 'node:net';
import { fileURLToPath } from 'node:url';
import { spawn } from 'node:child_process';
import { createHash, randomBytes } from 'node:crypto';
const base = path.dirname(fileURLToPath(import.meta.url));
const config = Object.create(null);
const flags = new Set(["--burst","--network","--calibrate-2mhz","--fullscreen"]);
const opts = new Set(["--rom","--mhz","--scale","--ram","--cpu","--initial","--startup"]);
for(let n=2;n<process.argv.length;n++) {
    const key=process.argv[n];
    if(Object.hasOwn(config,key)) throw new Error("Duplicate option "+key);
    if(flags.has(key)) config[key]=true;
    else if(opts.has(key) && n+1<process.argv.length) config[key]=process.argv[++n];
    else throw new Error("Unsupported firmware session option: "+key);
}
const mhz=config["--mhz"] || "8";
if (!["2","8"].includes(mhz) || !config["--rom"]) throw new Error("Choose R49 ROM and 2 or 8 MHz");
if(mhz==="2" && !config["--calibrate-2mhz"])
    throw new Error("2 MHz requires explicit consent to use a temporary calibrated R49 IEC copy");
const root = fs.mkdtempSync(path.join(os.tmpdir(),"x16-meatloaf-"));
let relay, child;
let relayError;
function close() {
    if(child && child.exitCode===null) child.kill();
    if(relay && relay.exitCode===null) relay.kill();
    fs.rmSync(root,{recursive:true,force:true});
}
process.on("exit",close);
process.on("SIGINT",()=>process.exit(130));
process.on("SIGTERM",()=>process.exit(143));
const sha = data=>createHash("sha256").update(data).digest("hex");
function checked(file, expected) {
    const data=fs.readFileSync(file);
    if(sha(data)!==expected) throw new Error("Unexpected SHA-256 for "+path.basename(file));
    return data;
}
const stock=checked(path.resolve(config["--rom"]),"b81654cc8c87ed96e3ffc7c8e7c312c9f3b7b870c7bb34de61e61eac931b819a");
let rom=path.resolve(config["--rom"]);
if(mhz==="2") {
    for(const [addr,old,val] of [[0xda48,0x20,0x08],[0xdadf,0x08,0x02],[0xdb76,0x20,0x08],[0xdb84,0x60,0x18]]) {
        const offset=addr-0xc000;
        if(stock[offset]!==old) throw new Error("R49 calibration operand mismatch");
        stock[offset]=val;
    }
    if(sha(stock)!=="d9ac91f088fef39d5204881cc6bf5b376d59a06e525bc2a8b54af2ea5d5b329c")
        throw new Error("R49 private calibration hash mismatch");
    rom=path.join(root,"calibrated.bin"); fs.writeFileSync(rom,stock,{flag:"wx"});
}
const image=path.join(base,"firmware.bin"), wasm=path.join(base,"esp_emu.js");
checked(image,"2c3f2f53b2a774264d8a1e1153892ac400752106525152b357c37728bbe270cd");
checked(wasm,"dc5a37b2d5f5027619569488dc2e38ffd68e0f20a80fd2ffce4c3cec1f1f6f2f");
checked(path.join(base,"esp_emu_bg.wasm"),"a254c096b60098d23ca346f16eb87f1896b5b33eb557957eb4c6d0187e47d4d5");
const args=[];
if(config["--scale"]) {
    if(!/^[1-4]$/.test(config["--scale"])) throw new Error("Unsupported display scale");
    args.push("-scale",config["--scale"]);
}
if(config["--ram"]) {
    if(!["512","1024","1536","2048"].includes(config["--ram"])) throw new Error("Unsupported RAM");
    args.push("-ram",config["--ram"]);
}
if(config["--cpu"]) {
    if(!["-c02","-c816"].includes(config["--cpu"])) throw new Error("Unsupported CPU option");
    args.push(config["--cpu"]);
}
if(config["--fullscreen"]) args.push("-fullscreen");
if(config["--initial"]) {
    const target=config["--initial"];
    if(!/^(ML:|https?:\/\/)/i.test(target) || /[\x00-\x1f\x7f"]/.test(target) || target.length>170)
        throw new Error("Enter a valid Meatloaf HTTP(S) URL or ML: code");
    if(!config["--network"]) throw new Error("Initial remote location needs network enabled");
    const startup=config["--startup"]||"mount";
    if(!["mount","list"].includes(startup)) throw new Error("Unsupported startup action");
    const script=path.join(root,"startup.bas");
    // INPUT# is illegal in direct BASIC. Run two numbered lines and
    // keep the resulting DOS error variable for the conditional LOAD.
    // Do not silently list the old directory when remote mounting fails.
    fs.writeFileSync(script,'10 OPEN15,8,15,"CD:'+target+'"\n20 INPUT#15,E,M$,T,S:CLOSE15:PRINT E;M$;T;S\nRUN\n'+
        (startup==="list"?'IF E=0 THEN LOAD"$",8\nIF E=0 THEN LIST\n':"NEW\n"));
    args.push("-bas",script);
}
delete process.env.X16_RESEARCH_RELAY_URL;
delete process.env.X16_RESEARCH_PTERM_PRG;
if(config["--network"]) {
    const token=randomBytes(24).toString("base64url");
    const sock=net.createServer();
    await new Promise((resolve,reject)=>sock.once("error",reject).listen(0,"127.0.0.1",resolve));
    const port=sock.address().port;
    await new Promise(resolve=>sock.close(resolve));
    const exe=path.join(base,process.platform==="win32"?"esp-emu-relay.exe":"esp-emu-relay");
    relay=spawn(exe,["--bind","127.0.0.1","--port",String(port),"--token",token,
                    "--max-connections","16"],{stdio:"ignore",windowsHide:true});
    relay.on("error",e=>{relayError=e;});
    let ready=false;
    for(let i=0;i<50;i++){
        if(relayError) throw relayError;
        if(relay.exitCode!==null) throw new Error("Firmware network relay stopped");
        try {
            const res=await fetch("http://127.0.0.1:"+port+"/version",{signal:AbortSignal.timeout(200)});
            if(res.ok){ready=true;break;}
        } catch {}
        await new Promise(resolve=>setTimeout(resolve,100));
    }
    if(!ready) throw new Error("Firmware network relay readiness timed out");
    process.env.X16_RESEARCH_RELAY_URL="ws://127.0.0.1:"+port+"/?token="+token;
    console.error("Firmware network: private per-session loopback relay; public destinations only");
}
process.env.X16_RESEARCH_SETTLE="1";
process.env.X16_RESEARCH_SRQ="1";
process.env.X16_RESEARCH_BURST=config["--burst"]?"1":"0";
process.env.X16_FIRMWARE_INTERACTIVE="1";
process.env.X16_FIRMWARE_ARGS=JSON.stringify(args);
console.error("Booting actual Meatloaf firmware; the X16 window opens after firmware READY.");
try {
    child=spawn(process.execPath,[path.join(base,"wasm_firmware_bridge.mjs"),wasm,image,path.join(root,"bridge.tsv"),
              path.join(base,"x16_firmware_node.node"),rom,mhz,"",""],
              {env:process.env,stdio:"inherit",windowsHide:true});
    const code=await new Promise((resolve,reject)=>{child.once("error",reject);child.once("exit",(code,signal)=>resolve(code??1));});
    process.exitCode=code;
} finally {
    close();
}
process.exit(process.exitCode??0);
