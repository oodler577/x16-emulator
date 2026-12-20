// SPDX-License-Identifier: BSD-2-Clause
// Headless research only. Node owns the published esp-emu WASM instance,
// with original firmware and direct co-simulation. X16 uses supervised
// anonymous pipes or the optional research-only in-process addon.
import fs from 'node:fs';
import { pathToFileURL } from 'node:url';
import { dirname, join } from 'node:path';
import { createRequire } from 'node:module';
import { createHash } from 'node:crypto';

const [modulePath, flashPath, tracePath, addonPath, romPath, mhz, scriptPath, marker] = process.argv.slice(2);
const interactive = process.env.X16_FIRMWARE_INTERACTIVE === "1";
const interactiveArgs = interactive ? JSON.parse(process.env.X16_FIRMWARE_ARGS || "[]") : [];
if (interactive && (!Array.isArray(interactiveArgs) || interactiveArgs.some(a=>typeof a !== "string")))
    throw new Error("Invalid interactive X16 arguments");
if (!modulePath || !flashPath || !tracePath) throw new Error("Expected WASM JS module, flash, trace");
console.log = (...args) => console.error(...args); // stdout is the reply pipe
const wasm = await import(pathToFileURL(modulePath));
await wasm.default({module_or_path: fs.readFileSync(modulePath.replace(/\.js$/, '_bg.wasm'))});
const emu = new wasm.WasmEmulator("esp32s3");
emu.set_psram_size(8 * 1024 * 1024);
emu.load_default_rom();
emu.set_boot_from_rom(true);
emu.load_firmware(fs.readFileSync(flashPath));

const relay = process.env.X16_RESEARCH_RELAY_URL;
const burstMode = process.env.X16_RESEARCH_BURST === "1";
const srqMode = process.env.X16_RESEARCH_SRQ === "1" || burstMode;
if (relay) {
    if (!addonPath || !/^ws:\/\/127\.0\.0\.1:[1-9][0-9]*\/\?token=[a-zA-Z0-9_-]{16,128}$/.test(relay))
        throw new Error("Network experiment requires a local token-protected relay and Node addon");
    // Original clean flash defaults, not personal networking credentials.
    emu.set_wifi_config("meatloaf", "meatloaf");
    emu.net_set_relay(relay);
}
const started = performance.now();
let tail = "", bootReady = false, gotIP = false;
while (performance.now() - started < 60000) {
    const s = emu.run_batch(100000);
    if (s) {
        process.stderr.write(s);
        tail = (tail + s).slice(-4096);
        if (tail.includes("READY.")) bootReady = true;
        if (tail.includes("IP_EVENT_STA_GOT_IP")) gotIP = true;
    }
    if (bootReady && (!relay || gotIP)) break;
    if (relay) await new Promise(resolve => setImmediate(resolve));
}
if (!bootReady) throw new Error("Firmware did not reach READY");
if (relay && !gotIP) throw new Error("Firmware did not associate and obtain an IP within the boot deadline");
if (relay) console.error("Original firmware Wi-Fi association confirmed");
const freq = emu.cycles_per_us();
if (!Number.isInteger(freq) || ![80, 160, 240].includes(freq)) throw new Error("Unexpected ESP clock");
const peer = "x16-iec";
const atn = 4, clk = 5, data = 6;
const mask = (1 << atn) | (1 << clk) | (1 << data) | (1 << 7) | (1 << 8);

// Only the subset of esp_cosim.proto v1 used by this supervised probe.
// Protobuf uint64 timestamps fit exactly in JS Number for the bounded run.
function v(n) {
    if (!Number.isSafeInteger(n) || n < 0) throw new Error("Invalid varint");
    const a = [];
    do { a.push((n % 128) | (n >= 128 ? 128 : 0)); n = Math.floor(n / 128); } while(n);
    return a;
}
const i = (f,n) => [...v(f*8), ...v(n)];
const m = (f,a) => [...v(f*8+2), ...v(a.length), ...a];
function fields(a) {
    let idx = 0;
    function read() {
        let n = 0, factor = 1;
        for (let j=0; j<10; ++j) {
            if (idx === a.length) throw new Error("Truncated varint");
            const b = a[idx++];
            n += (b & 127)*factor;
            if (b < 128) return n;
            factor *= 128;
        }
        throw new Error("Oversize varint");
    }
    const out = new Map();
    while (idx < a.length) {
        const key = read(), field = Math.floor(key/8), wire = key % 8;
        if (wire === 0) out.set(field, read());
        else if (wire === 2) {
            const size = read();
            if (size > a.length-idx) throw new Error("Truncated field");
            out.set(field, a.subarray(idx, idx+size)); idx += size;
        } else if (wire === 1 || wire === 5) {
            idx += wire === 1 ? 8 : 4;
            if (idx > a.length) throw new Error("Truncated fixed field");
        } else throw new Error("Unexpected protobuf wire type");
    }
    return out;
}

const trace = fs.openSync(tracePath, "wx");
let traceBuffer = "virtual_ns\tendpoint\tline\tlevel\n";
let auditing = false;
function event(time, endpoint, pin, high) {
    if (auditing || interactive) return;
    traceBuffer += `${time}\t${endpoint}\t${pin}\t${high}\n`;
    if (traceBuffer.length > 65536) flushTrace();
}
function flushTrace() { if (traceBuffer.length) fs.writeSync(trace, traceBuffer); traceBuffer = ""; }
let origin, waitingStamp, pins = 0, edges = 0, late = 0, maxLate = 0, dropped = 0, broadcastDropped = 0, registered = false;
let elapsed = 0, count = 0, levels = burstMode ? 15 : 7, srqTransitions = 0, srqTotal = 0, srqPacked = 0;
let burstFirstStamp, burstLastStamp, burstFirstWall, burstLastWall;
function drain() {
    for (;;) {
        const raw = emu.cosim_take_outbound();
        if (!raw.length) break;
        if (raw.length < 2) throw new Error("Short frame");
        const prefix = raw[0]+256*raw[1];
        if (prefix > raw.length-2) throw new Error("Bad topic");
        // Most frames contain only the absolute timestamp and the empty
        // TimeWaiting message. Recognize that exact protobuf shape without
        // allocating a Map for every grant; all other frames use the full
        // parser and retain the ClockSync/GPIO/reset checks.
        let pos = 2+prefix;
        if (raw[pos] === 8) {
            let stamp = 0, factor = 1, b;
            do {
                b = raw[++pos];
                stamp += (b & 127)*factor;
                factor *= 128;
            } while (b >= 128 && pos < raw.length && factor <= 2**56);
            ++pos;
            if (b !== undefined && b < 128 && Number.isSafeInteger(stamp) &&
                pos+3 === raw.length && raw[pos] === 0xca &&
                raw[pos+1] === 0x02 && raw[pos+2] === 0) {
                waitingStamp = stamp;
                continue;
            }
        }
        const msg = fields(raw.subarray(2+prefix)), stamp = msg.get(1) ?? 0;
        if (msg.has(5)) {
            const ack = fields(msg.get(5));
            if (ack.get(1) !== 1 || Buffer.from(ack.get(2)).toString() !== "esp32s3" || ack.get(5) !== 1)
                throw new Error("GPIO registration refused");
            pins = ack.get(7);
            if (!Number.isSafeInteger(pins)) throw new Error("Missing initial GPIO levels");
            origin = stamp; registered = true;
        }
        if (msg.has(3)) {
            const edge = fields(msg.get(3)), pin = edge.get(1) ?? 0, high = edge.get(2) ?? 0;
            if (pin >= atn && pin <= 8) {
                if (srqMode && pin === 7 && !auditing) {
                    if (((pins >> 7)&1) === high) throw new Error("Duplicate SRQ level");
                    event(stamp-origin, "firmware", pin, high);
                    if (burstMode) {
                        // Only the actual firmware SRQ span, not BASIC
                        // startup nor the host's capability preamble.
                        burstLastStamp = stamp;
                        burstLastWall = performance.now();
                        if (burstFirstStamp === undefined) {
                            burstFirstStamp = stamp; burstFirstWall = burstLastWall;
                        }
                        if (srqTransitions >= 12) throw new Error("Burst edge backlog overflow");
                        srqPacked |= (high | (((pins>>data)&1)<<1)) << (2*srqTransitions);
                    }
                    srqTransitions++; srqTotal++;
                }
                pins = high ? pins | (1<<pin) : pins & ~(1<<pin);
                if (pin <= data) { event(stamp-origin, "firmware", pin, high); edges++; }
            }
        }
        if (msg.has(41)) waitingStamp = stamp;
        if (msg.has(2)) {
            const sync = fields(msg.get(2));
            late = sync.get(1) ?? 0; maxLate = sync.get(2) ?? 0; dropped = sync.get(4) ?? 0; broadcastDropped = sync.get(3) ?? 0;
            if (late || dropped || broadcastDropped) throw new Error(`Co-simulation timing loss: late=${late} scheduled=${dropped} broadcast=${broadcastDropped}`);
        }
        if (msg.has(9)) throw new Error("Unexpected firmware reset");
    }
}
function send(packet) {
    emu.cosim_push_inbound(peer, Uint8Array.from(packet));
}
emu.cosim_attach(1000);
send(m(4,[...i(1,1),...m(2,Buffer.from(peer)),...m(3,m(1,[...i(1,mask),...i(2,mask)])),...m(3,m(23,[]))]));
emu.cosim_service(); drain();
if (!registered || waitingStamp === undefined) throw new Error("No co-simulation time claim registration");
origin = waitingStamp;
if (interactive || relay || process.env.X16_RESEARCH_SETTLE === "1") {
    // Boot may stop on an asynchronous Wi-Fi scheduling boundary. Settle the
    // clock claim while the X16 is not connected, then establish the epoch
    // from the confirmed suspended firmware clock.
    auditing = true;
    const before = waitingStamp;
    waitingStamp = undefined;
    send(m(40, i(1, 1000000)));
    emu.cosim_service();
    const uart = emu.run_until(freq*1000+256);
    if (uart) process.stderr.write(uart);
    emu.cosim_service(); drain();
    if (waitingStamp === undefined || Math.abs(waitingStamp-before-1000000) > 2000)
        throw new Error("Unable to settle network firmware time claim");
    console.error(`Pre-guest time claim settled: ${waitingStamp-before} ns`);
    origin = waitingStamp; edges = 0;
    auditing = false;
}
if (srqMode && (!addonPath || !((pins>>7)&1)))
    throw new Error("SRQ experiment requires in-process TimeClaim and a released initial SRQ");
const startCycles = emu.cycles();
console.error(`WASM-READY frequency=${freq} MHz origin=${origin} boot=${((performance.now()-started)/1000).toFixed(2)}s`);
const start = performance.now();

// Sparse optional wall-time profiling; it does not change virtual time,
// the protocol, or success criteria. Report samples separately from totals.
const profiling = process.env.X16_RESEARCH_PROFILE === "1";
let grantCount=0, sampleCount=0, sampledNs=0;
const sampleTimes={grant:0,run:0,drain:0};
const grantFrames = new Map();
function grant(ns) {
    let packet = grantFrames.get(ns);
    if (!packet) {
        packet = Uint8Array.from(m(40,i(1,ns)));
        if (ns <= 10000) grantFrames.set(ns, packet);
    }
    emu.cosim_push_inbound(peer, packet);
}
function advance(ns) {
    const cycles = ns*freq/1000;
    if (!Number.isSafeInteger(cycles)) throw new Error("Fractional ESP clock request");
    const sampled = profiling && (++grantCount % 1024 === 0);
    let t0=sampled ? performance.now() : 0, t1;
    waitingStamp = undefined;
    grant(ns);
    emu.cosim_service();
    if (sampled) { t1=performance.now(); sampleTimes.grant+=t1-t0; t0=t1; }
    // TimeClaim, not this upper bound, determines the stop. Allow a few
    // ESP cycles for the system-timer quantization, then validate TimeWaiting.
    const s = emu.run_until(cycles+64);
    if (sampled) { t1=performance.now(); sampleTimes.run+=t1-t0; t0=t1; }
    if (s) process.stderr.write(s);
    if (emu.cycles_per_us() !== freq) throw new Error("Firmware changed clock");
    elapsed += ns;
    emu.cosim_service(); drain();
    if (sampled) { sampleTimes.drain+=performance.now()-t0; sampleCount++; sampledNs+=ns; }
    if (waitingStamp === undefined || Math.abs(waitingStamp-origin-elapsed)>125)
        throw new Error(`Unexpected time grant end ${waitingStamp}, expected ${origin+elapsed}`);
}
function exchange(ns, next) {
    if (!Number.isSafeInteger(ns) || ns < 0 || ns > 1e10 || !Number.isInteger(next) || next < 0 || next > (burstMode ? 15 : 7))
        throw new Error("Bad X16 bridge request");
    while(ns) { const step=Math.min(ns,1000000); advance(step); ns-=step; }
    for (const [bit,pin] of (burstMode ? [[4,atn],[2,clk],[1,data],[8,7]] : [[4,atn],[2,clk],[1,data]])) {
        if ((next^levels)&bit) {
            const high = (next&bit) ? 1 : 0;
            event(elapsed,"host",pin,high);
            send([...i(1,waitingStamp),...m(6,[...i(1,pin),...i(2,high)])]);
        }
    }
    if (next !== levels) { emu.cosim_service(); drain(); }
    levels = next;
    if (srqTransitions > 16383) throw new Error("SRQ edge backlog overflow");
    const inputs = ((pins>>clk)&1)*2+((pins>>data)&1)+4*srqTransitions+(burstMode ? 64*srqPacked : 0);
    srqTransitions = 0; srqPacked = 0;
    ++count;
    if (!interactive && count % 10000 === 0) {
        flushTrace();
        console.error(`${count} exchanges; ${(elapsed/1e9).toFixed(6)}s virtual; ${edges} edges; ${((performance.now()-start)/1000).toFixed(1)}s wall; late=${late} max_late=${maxLate} dropped=${dropped} broadcasts_dropped=${broadcastDropped}`);
    }
    return inputs;
}
// Inherited anonymous pipes are blocking, no sockets/overlapped requests.
const buffer = Buffer.alloc(4096);
let pending = "";
let cleanEnd = false;
try {
    if (addonPath) {
        if (!romPath || !mhz || (!interactive && (!scriptPath || !marker))) throw new Error("Missing in-process X16 arguments");
        const addon = createRequire(import.meta.url)(addonPath);
        const fixture = !interactive && marker === "PTERM-WELCOME" ? fs.readFileSync(process.env.X16_RESEARCH_PTERM_PRG) : Buffer.alloc(0);
        if (fixture.length && createHash('sha256').update(fixture).digest('hex') !==
            "326d9d062e795a6a03f462cc6dbcd82bc0e9713acd8fa71c57c1f3cc1893816c")
            throw new Error("Diagnostic PTERM fixture hash differs");
        addon.start(["x16emu", "-rom", romPath, "-mhz", mhz, "-nohostfs",
                     "-research-firmware-iec", ...(srqMode ? ["-iec-srq"] : []), ...(burstMode ? ["-research-iec-burst"] : []),
                     ...(interactive ? interactiveArgs : ["-warp", "-echo", "raw", "-sound", "none", "-bas", scriptPath])],
                    exchange, interactive ? "" : marker, !interactive && marker === "PTERM-WELCOME", fixture);
        if (interactive) console.error("FIRMWARE-SESSION-READY: X16 window open; firmware IEC device 8 / network device 16");
        // Yield at bounded instruction-cycle intervals so the optional
        // local relay can service asynchronous network I/O between slices.
        while (addon.slice(16384)) await new Promise(resolve => setImmediate(resolve));
        if (marker === "FAST-LOAD-DONE") {
            if (!burstMode) throw new Error("Fast LOAD capture requires burst mode");
            fs.writeFileSync(join(dirname(tracePath),"fast-payload.bin"),addon.captureFastLoad(),{flag:"wx"});
        }
        if (addon.close() !== 0) throw new Error("X16 close failed");
        cleanEnd = true;
    } else for (;;) {
        const n = fs.readSync(0, buffer, 0, buffer.length, null);
        if (!n) { cleanEnd = true; break; }
        pending += buffer.toString("ascii",0,n);
        if (pending.length > 4096) throw new Error("Oversize X16 request");
        let newline;
        while((newline=pending.indexOf("\n"))>=0) {
            const line = pending.slice(0,newline); pending=pending.slice(newline+1);
            if (!/^\d+ \d+$/.test(line)) throw new Error("Malformed X16 request");
            fs.writeSync(1, String(exchange(...line.split(" ").map(Number)))+"\n");
        }
    }
} catch (err) {
    if (err.code !== "EPIPE") throw err;
    cleanEnd = true;
} finally {
    flushTrace();
    console.error(`WASM bridge: ${count} exchanges, ${edges} edges, SRQ=${srqTotal}, ${(elapsed/1e9).toFixed(6)}s virtual, ${((performance.now()-start)/1000).toFixed(2)}s wall; late=${late} max_late=${maxLate} dropped=${dropped} broadcasts_dropped=${broadcastDropped}; cycles=${emu.cycles()-startCycles}`);
    if (burstMode && burstFirstStamp !== undefined)
        console.error(`Firmware SRQ span: ${srqTotal} edges, ${((burstLastStamp-burstFirstStamp)/1e6).toFixed(3)}ms virtual, ${(burstLastWall-burstFirstWall).toFixed(3)}ms wall`);
    if (profiling) console.error("Grant profile (every 1024th grant; ms wall): "+JSON.stringify({grantCount,sampleCount,sampledNs,...sampleTimes}));
    // ClockSync counters are periodic. Process one more isolated heartbeat
    // after the guest has disconnected to audit the last sub-ms interval.
    // Do not include this final heartbeat in guest-transfer measurements.
    const finishedElapsed = elapsed;
    auditing = true;
    if (cleanEnd && !late && !dropped && !broadcastDropped) {
        try {
            advance(1000000);
            console.error(`Final heartbeat audit after ${finishedElapsed}ns: late=${late} scheduled_dropped=${dropped} broadcasts_dropped=${broadcastDropped}`);
        } catch (err) { console.error(err); process.exitCode=1; }
    } else process.exitCode=1;
    fs.closeSync(trace);
    if (relay) {
        // The relay owns recurring reconnect timers. This is a single-use
        // supervised process, not a browser tab. Tear down before exit.
        emu.net_set_relay("");
        emu.free();
    }
}
if (relay && !interactive) process.exit(process.exitCode ?? 0);
