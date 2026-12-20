# Actual firmware runtime feasibility

Reference verified 2026-12-19: official Meatloaf S3 Pro release
1.4.985e6f45 (20261219.00), source 985e6f4545fc98289f36b081fef7cc0890d374c8.
[Official flasher](https://flash.meatloaf.cc/) and [source](https://github.com/idolpx/meatloaf/tree/985e6f4545fc98289f36b081fef7cc0890d374c8).

The original flasher ZIP booted to READY in Espressif's
[esp-emulator v1.6.0](https://github.com/espressif/esp-emulator/releases/tag/v1.6.0)
on x86-64 Linux. The assembled 16 MiB flash used the release.json offsets,
filled unused bytes with 0xFF and passed 8 MiB PSRAM. The emulator used
restricted user-mode networking, no physical SD card, and no real credentials.
The boot log reports setup complete and attachment of printer 4, drive 8
(drives 9–15 disabled), network 16, clock 29 and control 30.
The firmware was not tested on a physical board.

The unmodified official S3 Pro image (flasher ZIP SHA-256
`42f3ceaa743c86e1e88ceb6bf66bc64f71648aeb2faa9284807258ccd136788f`,
merged flash SHA-256
`efd0be0144ef0edf1efc1191c1a452941ccdbfecb877dc7944ce1dca9b93bba5`)
also acknowledged a simulated IEC ATN assertion and release on DATA.
The GPIO/lockstep prototype granted 1000 successive 1 us intervals in
0.232 seconds on the Linux host (232 times their real-time duration).
This measures the current socket-based grant loop, not overall emulation
speed or the limit of an optimized bridge. The independently reproducible
probe is `tools/probe_meatloaf_firmware.py`; run it with `--help` for
image preparation and runtime arguments. Firmware files are not bundled.

## Remaining execution work

- ESP emulator's native binary is available for Linux/macOS, and a WASM
  build exists; v1.6.0 does not publish a native Windows executable.
- The documented cosim TCP protocol provides GPIO claims, per-transition
  observations and an explicit TimeClaim/TimeGrant/TimeWaiting lockstep
  mechanism. Use the S3 Pro mapping ATN=4, CLK=5, DATA=6, SRQ=7, RESET=8.
- Use bounded, measured lockstep (especially at 2/8 MHz); never silently
  skip line transitions. Determine whether native emulation beside the X16
  can meet acceptable wall-time throughput. If a socket-based bridge is
  too slow, evaluate a local WASM integration or other low-overhead bridge.
- Extend the successful isolated IEC acknowledgment probe to real bus
  integration, then directory and PRG transfers, then
  networking using a restricted local fixture, and only then enable runtime
  firmware selection in the launcher. Firmware owns all of its devices.
  Reject collisions with the X16 HostFS, SD, 1541 and any PRG loader.
  Firmware mode must have a separate persistent flash/SD working copy.
- Preserve existing native mode until actual firmware is working on Windows
  and Linux. Do not present any unsupported firmware image field as usable.

The boot experiment establishes binary execution. It and isolated GPIO acknowledgment do not yet prove
integrated IEC electrical timing, full firmware peripheral compatibility, Wi-Fi
configuration or integrated X16 application execution.

## Follow-up: measured grant durations and integration plan

The separate research branch adds `--benchmark-sweep` to the probe. On the
same VM, a second successful boot and GPIO acknowledgment gave:

| Quantum | Number | Virtual seconds | Wall seconds | Wall/virtual |
| --- | ---: | ---: | ---: | ---: |
| 1 us | 1000 | .001 | .367 | 367.32 |
| 10 us | 1000 | .010 | .299 | 29.86 |
| 100 us | 1000 | .100 | .839 | 8.39 |
| 1 ms | 100 | .100 | .607 | 6.07 |
| 10 ms | 100 | 1.000 | 4.141 | 4.14 |

These are idle firmware experiments, not a throughput benchmark for IEC
or an optimized bridge. Coarse grants do not solve protocol synchronization:
a guest polling IEC lines can observe transitions between these grants,
and the firmware can assert SRQ while the guest is doing unrelated work.
Do not use a coarse grant to hide an edge or change its emulated time.

### Implementation checkpoints

1. Establish a single virtual-time contract for X16 VIA, GPIO master and
   firmware. Implement an isolated external firmware endpoint, applying
   open-collector wired-AND resolution for ATN, CLK, DATA, SRQ and RESET.
   Device output events must preserve their ordering and timestamps.
   Verify reset/attention followed by LISTEN, TALK, secondary address,
   end-of-information, status and directory transfer with the actual binary.
2. Benchmark event-driven synchronization, batched messages and relevant
   CPU/VIA event boundaries. Explore in-process or WASM execution as needed;
   retain a slow, deterministic reference only if its timing is correct.
   Set explicit acceptable wall-time budgets for 2 and 8 MHz transfers.
   Do not run a host socket wait in the ordinary native IEC CPU path.
3. Validate full original firmware behavior through the running X16 guest.
   Test PRG load/save, ML resolution, HTTP request methods/status, networking,
   directory navigation, printer/clock/control as applicable, flash/SD/NVS
   persistence and reconnect/reset. Use isolated local fixtures for writes.
   Prove Windows and Linux host support, including dependencies and cleanup.
4. Tie the X16 VIA1 CB1 SRQ input and any required bidirectional shift/data
   behavior to the actual board revision and reference guest software.
   Compare against physical hardware and a real 1571/Meatloaf trace. Native
   notification is not evidence for complete burst transfers; add a separate
   opt-in fast-serial capability only after negotiation and data transfer pass.
5. Expose the verified firmware backend in Advanced and keep native as the
   ordinary default. Runtime image selection must validate supported board
   and image layout, copy immutable images into a designated persistent
   firmware-instance directory and never overwrite the supplied image.
   Expose runtime/probe status, firmware build, flash/SD paths, reset controls
   and diagnostics. Unsupported firmware/fast-serial options stay visible and
   disabled, with a short reason. Do not store real Wi-Fi credentials or
   embed images in launcher profiles. Configure host networking deliberately.
6. Reserve firmware device IDs as a single backend, not parallel duplicate
   native devices. The observed unconfigured firmware claims 4, 8, 16, 29,
   30, not native drive 10. Discover/read the instance configuration, prevent
   SD/HostFS or drive collisions and show the resolved map before launch.
   SD is fixed at 8; resolve firmware drive 8 before permitting coexistence.
   Preserve incompatible stored values so the user can fix the configuration.
   Do not silently renumber physical/firmware devices. Only after this map is
   known permit firmware startup mount/run with the selected available drive.

Reference native preview remains a separate backend, and its firmware image
control must not be enabled until these runtime gates pass.

## Dec 19 continuation: actual IEC bytes

The standalone IEC master now implements standard serial LISTEN/TALK,
secondary addressing, EOI, UNLISTEN/UNTALK and channel close. With the
unmodified firmware image named above it passed:

| Operation | Result |
| --- | --- |
| Device 8, channel 15 | 34 bytes, `73,MEATLOAF CBM 20261218.23,00,00` + CR |
| Device 8, channel 0, `$` | 671 bytes, 21 complete directory records |
| Device 8, channel 0, `WEDGE` | 297 bytes, exact match to the PRG in the pinned firmware source |

WEDGE SHA-256:
`566099b5d4ebac4ebf480062728f64d6ec7bb00a7fd4f07434ac124528776301`.
The PRG transfer alone took 11.93 seconds wall time for .508 seconds of
firmware time, including open, read, EOI and close. It was verified as data,
not executed. It is not an X16 application.

Reproduce with owned local copies of esp-emu, the original release ZIP and
the source PRG. Use a new log/output path for each run.

```sh
python3 tools/probe_meatloaf_firmware.py \
  --esp-emu /path/to/esp-emu --image /path/to/meatloaf.zip \
  --log /tmp/firmware-iec.log --iec-prg WEDGE /path/to/WEDGE.prg
```

### Stock R49 proof of communication

An intentionally slow, **Linux-only headless research endpoint** is
compiled only with `-DFIRMWARE_IEC_RESEARCH=ON`. It is not a frontend feature,
not an alternate spelling of `-meatloaf`, and not a Windows or production
runtime. The normal default build excludes it entirely. It accepts only
a supervised pipe connection and no other IEC/HostFS/SD/serial backend.
The Python supervisor owns esp-emu, the temporary flash image, its
loopback socket, the timeout and both child processes. Networking is
restricted and flash is discarded after each run.

```sh
cmake -S . -B build-firmware-research \
  -DFIRMWARE_IEC_RESEARCH=ON -DENABLE_FLUIDSYNTH=OFF \
  -DENABLE_LTO=OFF -DCMAKE_BUILD_TYPE=Release
cmake --build build-firmware-research -j4
python3 tools/run_x16_firmware_probe.py \
  --esp-emu /path/to/esp-emu --image /path/to/meatloaf.zip \
  --x16emu build-firmware-research/x16emu --rom /path/to/r49-rom.bin \
  --mhz 8 --timeout 120 --output /tmp/r49-firmware-status
```

The guest is stock R49 BASIC, using OPEN/GET#/CLOSE on device 8, channel 15.
Its normal autoboot probe for AUTOBOOT.X16 clears the original 73 status,
so the BASIC program observes the **real** firmware response
`00, OK,00,00` followed by its own FIRMWARE-DONE marker. At 8 MHz this
passed. No status or directory data is fabricated by the supervisor.

At 2 MHz the R49 guest stalled early in the autoboot transaction. The
captured host/firmware trace shows much longer host holds and a short
firmware data pulse. Timing/protocol negotiation must be investigated;
a slower guest is not assumed to be a compatible guest. A full root
directory LOAD at 8 MHz progressed through entries but did not complete
within the 300-second wall timeout (789,726 exchanges, 11,332 observed
firmware edges, 1.140248 seconds of virtual time). A second run using
`--filtered-directory` **passed**: stock R49 loaded `"$:WEDGE"` and LIST
printed the MEATLOAF CBM header, WEDGE PRG, 2.39 MBYTES FREE and READY.
The guest completed after 599,519 exchanges, 3,278 observed firmware edges,
1.154469 seconds of virtual time and 236.49 seconds of wall time.
The filtered transfer establishes real guest directory compatibility over
standard IEC at 8 MHz, but not a complete unfiltered guest listing or
guest PRG load. For a repeat, append `--filtered-directory` and use
`--timeout 360` and a fresh output directory.

The endpoint advances from first ATN, accumulates X16 cycles into
nanoseconds, passes host changes on instruction boundaries, and samples
firmware CLK/DATA on guest VIA reads. It does not model continuous time
during ROM boot, asynchronous interrupts, RESET after activation, SRQ,
full 1571 fast serial or bus-accurate sub-instruction events. The trace
preserves observed co-simulator edge timestamps. Synchronous supervised
pipe exchanges intentionally stall the headless guest and are unsuitable
for an interactive emulator. Do not expose this mode in the launcher.

Native Meatloaf HTTP, local files, ML codes, TCP/Telnet/UDP, SRQ and the
native X16 terminal remain available with research compiled but not
selected. Native regression tests passed in the research build at 2 and
8 MHz. The default build also compiled with research OFF and passed the
native same-session regression. Invalid, unsupervised and mixed-backend
research invocations were rejected.

Next gates: resolve 2 MHz negotiation against an actual hardware trace,
improve the reference lockstep throughput without skipping guest-visible
edges, implement continuous-time/reset and SRQ/fast-serial semantics, then
test original firmware network/ML/PRG operations and build a Windows
runtime. Native remains the normal launcher option until those pass.

## Dec 19 performance continuation: direct WASM time-claim runtime

**Current research result:** the actual S3 Pro firmware successfully
supplies the full root directory and WEDGE PRG to stock R49 at 8 MHz.
The 2 MHz failure is also understood and reproducibly resolved with
an explicit, private **IEC-timing-only R49 copy**. Do not silently
patch a user's installed ROM, substitute native Meatloaf, or enable
the experimental backend in the launcher.

The native esp-emu executable's co-simulation TCP TimeGrant/TimeWaiting
round trip per VIA read is costly. The published esp-emu 1.6.0 WASM
module exposes the same co-simulation protocol directly to JavaScript.
`tools/wasm_firmware_bridge.mjs` hosts that binary in Node.js with
the original firmware image and no relay/network enabled. It receives the
X16's existing supervised pipe requests directly, registers GPIO and
TimeClaim, advances to each exact grant boundary, drains timestamped
firmware events and drives host transitions at the returned TimeWaiting
timestamp. The bound is verified within 125 ns (timer quantization).
It never bulk-skips polled VIA reads or fabricates firmware status or
file data. The Linux TCP probe remains the slower reference. Both
use the same X16 research-only C endpoint.

Reference assets (download/extract externally, not bundled):
- [esp-emu v1.6.0 release](https://github.com/espressif/esp-emulator/releases/tag/v1.6.0),
  `esp-emu-1.6.0-wasm.tar.gz` SHA-256
  `781d255ed43d25341c14ee420b4c8ee2d0d80e7c4a7a2287e4abdbd0567e568b`.
- `www/pkg/esp_emu.js` SHA-256
  `dc5a37b2d5f5027619569488dc2e38ffd68e0f20a80fd2ffce4c3cec1f1f6f2f`.
- `www/pkg/esp_emu_bg.wasm` SHA-256
  `a254c096b60098d23ca346f16eb87f1896b5b33eb557957eb4c6d0187e47d4d5`.
- Node.js 22.23.4 on the DC VM; the pinned original Meatloaf S3 Pro ZIP
  and R49 ROM remain external assets. No images or ROMs committed.

Run the same harness with `--wasm-module` in place of `--esp-emu`.
Each run uses a new output directory and disposable flash. The bounded
headless mode remains Linux-only.

```sh
python3 tools/run_x16_firmware_probe.py \
  --wasm-module /path/to/www/pkg/esp_emu.js \
  --image /path/to/meatloaf.zip \
  --x16emu build-firmware-research/x16emu --rom /path/to/r49-rom.bin \
  --mhz 8 --directory --timeout 420 --output /tmp/root-8
```

Replace `--directory` with `--prg-reference /path/to/WEDGE.prg` and
use a new output directory to prove the actual KERNAL LOAD. Use the
original WEDGE from `data/BUILD_IEC.16m/wedge` at the pinned Meatloaf
source commit above. The probe calls KERNAL SETNAM/SETLFS/LOAD with
secondary address zero and destination $7000, checks carry and end
address, and reads back **all 295 payload bytes** through BASIC PEEK.
Its reference PRG includes the two-byte load address; the standalone
IEC probe independently verified the entire 297-byte file. The C64
program is never executed on the X16. Payload SHA-256:
`2d6c5550903583bd32e4afdaca3fe5008d542cfc8c5d3e39b710801d8ffea193`.

### Measurements on the DC VM

The first complete runs, including status then the requested file
operation, gave these guest-bridge durations (firmware boot excluded).
These are observed wall durations under VM load, not controlled
microbenchmarks or a real-time performance promise.

| Runtime / guest | Operation | Exchanges | Firmware edges | Virtual seconds | Wall seconds |
| --- | --- | ---: | ---: | ---: | ---: |
| Native esp-emu TCP / stock 8 MHz | Full directory | 1,398,427 | 16,138 | 1.990288 | 568.30 |
| Direct WASM / stock 8 MHz | Full directory | 1,399,639 | 16,138 | 1.992328 | 143.04 |
| Direct WASM / stock 8 MHz | WEDGE KERNAL LOAD | 529,730 | 7,482 | 1.052309 | 45.29 |
| Direct WASM / retimed 2 MHz | Full directory | 343,403 | 16,138 | 2.454772 | 49.86 |
| Direct WASM / retimed 2 MHz | WEDGE KERNAL LOAD | 130,956 | 7,482 | 2.090854 | 26.56 |

Full root LOAD and LIST returned all 21 records (header, 19 named
entries, free space), including each expected entry in order and READY.
The 8 MHz WASM root run was about **4.0x faster** than the TCP reference.
Using `tools/compare_firmware_traces.py`, all 3,522 host and 16,138
firmware ordered line transitions matched across all three root runs.
The 8 MHz and retimed 2 MHz PRG runs also matched all 2,880 host and
7,482 firmware transitions. This checks the event sequence, not identical
timestamps. WASM TimeWaiting synchronization checked zero late and
scheduled-dropped events; subsequent verification also checks dropped
broadcasts and performs a final heartbeat audit after the guest disconnects.

The final repeat with both drop counters and the heartbeat audit enabled
passed all four tests. All repeated transition counts and per-endpoint
sequences matched the reference/other clock, respectively. No late,
scheduled-dropped or broadcast-dropped events were reported. Guest-bridge
durations in that repeat were 139.13 s (8 MHz full directory), 43.36 s
(8 MHz PRG), 44.02 s (retimed 2 MHz full directory), and 21.49 s
(retimed 2 MHz PRG). The complete repeat, including firmware boot, was
151.59, 56.90, 55.34, and 35.70 s respectively.

### 2 MHz diagnosis and repair (explicit research mode)

Stock R49 defines `mhz = 8` in `kernal/declare.s` at tag r49
([source](https://github.com/X16Community/x16-rom/tree/ac5356c54586771c70ed25762ed5982894ce967d)).
Its standard serial loop in `kernal/cbm/serial.s` uses 8 MHz
cycle-counted delays and timer constants even if the emulator is set to
2 MHz. The unrevised 2 MHz trace holds CLK low for around 262–278 us
between bits. The firmware's `IECBusHandler::receiveIECByteATN`
detects JiffyDOS if the final bit's CLK rise is delayed over 200 us and
responds with an 80 us DATA low pulse. The genuine 2 MHz trace shows that
pulse at precisely that point; the stock X16 interprets it as a framing
failure and stalls. The direct WASM runtime reproduced the same failure.

The `--retime-r49-iec` switch creates a temporary copy of the exact
hash-pinned official R49 ROM with **four immediate operands changed**:

| Bank 0 address | Operand | Old | New |
| --- | --- | --- | --- |
| $DA48 | serial send frame timer | $20 | $08 |
| $DADF | receive EOI timer | $08 | $02 |
| $DB76 | 1 ms timer | $20 | $08 |
| $DB84 | serial delay loop count | $60 | $18 |

This is not a global CPU speed hack, not a firmware change, and not a
patched ROM distribution. The X16 still runs at 2 MHz and firmware
time advances from actual X16 cycles. The copy is exclusive, temporary,
restricted to the known R49 hash
`b81654cc8c87ed96e3ffc7c8e7c312c9f3b7b870c7bb34de61e61eac931b819a`
and exact opcodes. Its SHA-256 is
`d9ac91f088fef39d5204881cc6bf5b376d59a06e525bc2a8b54af2ea5d5b329c`.
All other bytes of the ROM remain identical. It is never applied at 8 MHz,
never applied to a different ROM and never overwrites an existing file.
Only this diagnostic's IEC timing is calibrated; the rest of R49 was not
retimed or certified for operation at 2 MHz.

Use the command above with `--mhz 2 --retime-r49-iec`. The full
directory and KERNAL PRG payload tests then pass against the actual,
unmodified firmware. Stock R49 at 2 MHz **still stalls**. The launcher
does not silently generate or select a retimed ROM. A production solution
would need explicit clock-aware ROM handling or a verified compatible ROM
and a supported interactive runtime.

### Remaining gates

- The WASM path removes per-read TCP overhead and improves measurable
  throughput substantially, but is still too slow and synchronous for
  interactive use. Investigate an in-process or more efficient IPC
  integration with the same TimeClaim/edge correctness checks.
- Actual network/ML, persistent flash/SD, continuous time and reset,
  SRQ/1571 fast serial and the firmware's network/terminal protocol are
  not yet validated. Windows runtime/installer integration remains open.
- The production native backend, including native networking and terminal
  tests, remains unchanged and passed at both 2 and 8 MHz. The launcher
  code and released preview remain untouched in this round; launcher
  documentation reflects the new research results.

## Dec 19 interactive-runtime continuation (DC VM)

The optional Linux-only `x16_firmware_node.node` module puts the X16
interpreter in the same Node process as the published ESP WASM runtime,
removing the synchronous pipe context switch at each VIA read. CPU stepping
is bounded so network I/O can be serviced between slices. The original
Meatloaf S3 Pro binary (1.4.985e6f45) and flash assets are unmodified.
The verified TimeClaim/TimeWaiting path remains authoritative; a separate
direct-clock/gpio_set_input experiment read correct WEDGE bytes but added
two firmware transitions, so it was rejected and is not in this code.

Build (Linux: SDL2/curl/libssh2/zlib, Node 22 and Node-API headers):

```sh
cmake -S . -B build-firmware-node \
  -DFIRMWARE_IEC_RESEARCH=ON -DFIRMWARE_IEC_NODE_RESEARCH=ON \
  -DENABLE_FLUIDSYNTH=OFF -DENABLE_LTO=OFF -DCMAKE_BUILD_TYPE=Release
cmake --build build-firmware-node --target x16_firmware_node -j4
```

Use the existing probe flags plus
`--node-addon build-firmware-node/x16_firmware_node.node`. In this
**isolated diagnostic supervisor only**, `--mhz 2` now selects the
hash- and instruction-signature-validated, four-operand R49 IEC timing
copy automatically. The original ROM is never modified; unknown ROMs are
rejected. `--retime-r49-iec` is a backwards-compatible explicit alias,
and `--stock-r49-iec` deliberately reproduces the stock 2 MHz failure.
Native `-meatloaf`, normal emulator launches and the launcher are not
retimed. No Windows build is implied.

Observed timings before concurrent network experiments (same full
status+operation test, guest bridge only, excluding initial ESP boot):

| Test | Pipe WASM (s) | In-process (s) | Virtual time (s) |
| --- | ---: | ---: | ---: |
| 8 MHz root LOAD/LIST | 139.13 | 23.34 | 1.992328 |
| 8 MHz WEDGE LOAD | 43.36 | 11.80 | 1.052309 |
| 2 MHz calibrated root LOAD/LIST | 44.02 | 19.17 | 2.454772 |
| 2 MHz calibrated WEDGE LOAD | 21.49 | 14.31 | 2.090854 |

In-process root directory and WEDGE results passed at both CPU settings.
Full root traces match TCP-reference sequences (3,522 host and 16,138
firmware transitions); WEDGE traces match previous verified sequences
(2,880 host and 7,482 firmware). All strict audits reported zero late,
scheduled-dropped or broadcast-dropped events. The complete 8 MHz
root run was 32.40 s including boot versus 151.59 s for the pipe
repeat. This is still not real-time/interactive; CPU/runtime throughput
is now the major constraint, and all timings are observed VM results.

### Real networking and SRQ notification

The original firmware associated with the virtual Wi-Fi network using
the clean image's default credentials and obtained an IPv4 address. A
network-specific initial idle grant settles TimeClaim before the guest
epoch; the X16 traffic still uses the 125 ns boundary tolerance and
strict drop audit. The first attempt without this pre-roll failed a
312 ns synchronization check; no tolerance was relaxed.

The explicit network probe wrapper uses an official **local** esp-emu
relay (tested 2.1.0) protected by an ephemeral token. For ML, only
`api.meatloaf.cc` and `x16files.com` on ports 80/443 are allowed. For
terminal, it binds a private loopback fixture, allows only its single
test port, and does not enable LAN/public listeners. No ordinary
firmware runs have networking enabled. No user credentials or persistent
flash are used.

```sh
python3 tools/run_firmware_network_probe.py \
  --relay /path/to/esp-emu-relay --mode ml-directory \
  --wasm-module /path/to/esp_emu.js \
  --node-addon build-firmware-node/x16_firmware_node.node \
  --image /path/to/meatloaf.zip --rom /path/to/r49-rom.bin \
  --x16emu build-firmware-research/x16emu --mhz 8 \
  --output /tmp/ml-live
```

The actual firmware resolves `ML:X16DEMO64` via the public service and
mounts `http://x16files.com/ml/x16demo.d64`. The guest subsequently uses
`LOAD"$",8` and LIST. All nine expected PRGs were checked in order
(FM, DHUNTER, PETINVADERS, PETAXIAN, TRAINYARD, TEHTRIZ, CRAZYPONG,
X16CLOCK, STARFIELD). Independent disk digest:
`d6dddc651d0ec0c815dad14d883e687d8e44e53e785bf72f2cbf61d22f9db550`.
The clean repeat took 74.57 s including Wi-Fi boot, 36.90 s at the
guest bridge; zero timing losses. This is a live read-only check,
not the previously native resolver fixture.

For `--mode terminal` the wrapper creates the fixture and sends
PTERM-WELCOME. The pinned rebuilt X16-native PTERM PRG is deliberately
loaded into RAM after BASIC initialization by the test harness (only
the program load is bypassed; no network response is synthesized).
The first HTTP PRG transfer test stalled after HTTP socket errors
against the local fixture; that transfer is not represented as a PASS.
The actual network device path identified a firmware case-sensitivity
issue: the existing uppercase PETSCII STATUSB returned text status,
while lowercase cc65 `statusb,2` produces the actual binary response.
PTERM-X16 was rebuilt with that spelling; native terminal tests pass at
2 and 8 MHz, with SRQ off and on.

In the in-process experiment, firmware GPIO7 transitions are observed
and queued to VIA1 CB1 in order, even when both edges of a pulse
arrive in one grant. With SRQ selected, time is also advanced at
instruction boundaries after accumulated 2 us (or one instruction,
whichever is longer), so the guest's idle loop can receive notification.
This is **SRQ service-request notification only**, not a bidirectional
1571/C128 burst shifter. At 8 MHz the actual firmware returned the
fixture's greeting and 46 GPIO7 transitions were captured/forwarded,
with zero late/dropped events. The repeat via the reproducible network
wrapper passed at 8 MHz (44 edges) and automatically calibrated
2 MHz (28 edges), respectively 7.08 and 8.05 seconds at the guest
bridge, 40.99 and 41.60 seconds including Wi-Fi boot. The first 2 MHz
attempt closed the local fixture after receiving one guest byte; the
test was corrected to keep the socket open, not to alter timing.
The guest stops at the greeting; this does not prove bidirectional
session behavior, disconnect UX or that the PTERM polling fallback
was never used.

The pinned firmware source's IEC_FP_FAST_SERIAL constant is a protocol
identifier, with no other source references (not an enable switch).
The guest VIA code still has a shift-register TODO and IEC DATA is
wired to PB7/PB5 rather than CB2; only SRQ goes to CB1. Full burst
compatibility requires an explicit hardware/wiring model and firmware
implementation/negotiation validation. Do not advertise it on the
basis of successful SRQ pulses.

Native regression: research-enabled and research-disabled builds
compiled; native file/HTTP/ML and network TCP/Telnet/UDP and terminal
regressions passed. The native checkout remains unchanged. This
research is headless, single-use, Linux-only: no continuous reset,
persistent flash/SD, Windows or launcher release. The launcher must
keep native Meatloaf as the working default and firmware/burst choices
unavailable until those gates and interactive performance are met.

## Dec 19 follow-on: firmware execution and bidirectional SRQ/DATA

**DC-only research; no released backend changes.** Original firmware source
pinned at `985e6f4545fc98289f36b081fef7cc0890d374c8`. Native emulator remains
`43272e2`; file, HTTP/comma URL, ML short code, read-only, TCP/Telnet/UDP,
and PTERM tests all pass at 2 and 8 MHz. Feature-disabled research build
also compiles.

Actual vendor ESP interpreter long-grant benchmark (no X16 or host polling)
was 3.67x real-time duration at 1 ms grants and 4.11x at 10 ms. There is a
fundamental interpreter cost before the IEC host overhead. A strict
TimeWaiting exact-shape decoder and an optional sparse profiler were added;
the complete root listing still passed with unchanged virtual durations and
16,138 edges at both MHz settings. The wall measurement was under concurrent
compilation, so **do not claim a speedup**. Filtered directory at 8 MHz
under load: 1.156444 s virtual, 14.00 s at bridge, 23.15 s including boot.
The sampled grant stages accounted for 1.562 ms grant/service, 5.382 ms
run_until, and 1.201 ms drain across 586 sampled grants (not full-run
percentages). Final heartbeat had zero timing losses.

The firmware was rebuilt locally with PlatformIO / ESP-IDF 5.5.3 for LOLIN
S3 Pro. Build succeeded from pinned source, 4,424,992 app bytes. Combined
with official factory storage and update partition after verifying exact
partition table geometry. The resulting 16 MiB image passed the actual R49
DOS-status guest at 8 MHz (0.323330 s virtual, 4.71 s bridge) and with the
private calibrated 2 MHz ROM (0.609547 s virtual, 5.89 s bridge); zero late
or dropped events. This baseline is not the burst-modified firmware.

`-research-iec-burst` is Node research-only, requires `-iec-srq`, and
explicitly models CB1 bidirectional SRQ clock and CB2 open-collector DATA
on the virtual adapter. It does not claim physical X16 CB2 wiring. ACR
mode 3 external rising-edge shift-input and mode 5 T2-clocked shift-output
transfer MSB first, stop after eight bits, and set SR IFR. Host shift cycles
advance one PHI2 cycle at a time; firmware edges carry the DATA sample
**at each edge**, not just a pulse count/final pin level. Mode 0 notification
is unchanged. All 256 bytes in both directions at 2 and 8 MHz pass the
actual C bus/VIA test, including IRQ, abort, ninth-edge rejection and
open-drain resolution. An R49 BASIC guest against a synthetic electrical
fixture passed 0xA5 TX, 0x69 RX with precise 5-us half-period at both speeds.
These tests are not actual firmware negotiation or hardware verification.

The new firmware candidate (`research/x16-fast-serial-candidate`,
`0b4e31c6`) introduces preamble detection, listener response, and MSB-first
GPIO SRQ/DATA shift routines into the actual IECBusHandler. It retains
ordinary IEC addressing and EOI/ACK and only attempts fast mode after a
capability preamble; it targets **only the unsplit LOLIN S3 Pro wiring**.
Its IECBusHandler compiled as an ESP32-S3 object, including all fastSerial
symbols. It is a candidate, not C128 compatibility proof or U0 block
command support. Complete image build and direct master and R49 fast
status guest tests are staged; positive results require genuine eight
firmware SRQ clocks per byte and exact payload. The fast guest against
unmodified firmware emitted a real 5-us preamble and reported shift
timeout with zero data rather than passing on standard IEC.

A separate candidate (`research/x16-fast-serial-idle`, `c3465d1b`) stops
busy polling only on a fully idle bus, wakes on ATN/RESET ISR notification,
and resumes ordinary device service within one RTOS tick. Its two modified
ESP32-S3 translation units compile. It is **not** included in the first
candidate image and is not considered proven faster. Performance must be
measured with the same workload and without parallel builds. A separate
80 MHz *ESP32* CPU config experiment (not altered wall time or X16 cycles)
is gated by the 160 MHz candidate standard compatibility tests, both X16
2/8 MHz. If interpreter execution still dominates, investigate native
accelerated execution with a GPIO/TimeClaim contract rather than dropping
edges/grants.

Tests:
- `tests/iec_burst_via_test.c`: link actual `src/via.c` and `src/iec_bus.c`
  with `-DFIRMWARE_IEC_RESEARCH -DFIRMWARE_IEC_RESEARCH_NODE`.
- `tests/test_iec_burst_guest.mjs`: research addon, pinned R49 ROM, 2 or 8;
  dummy SDL video/audio. Electrical fixture only.
- `tools/probe_meatloaf_fast_serial.py`: actual firmware on native esp-emu;
  preamble, fast filename write, ACK, full directory, exact WEDGE, then
  standard IEC fallback. No fabricated payloads.
- `tools/run_x16_fast_guest.py`: actual X16 assembly status reading via SR
  with pinned ROM and WASM addon. Negative control expects fast shift
  timeout on the original firmware, candidate expects full status and
  exact firmware SRQ edges. Neither is transparent KERNAL burst LOAD yet.
- `tools/assemble_meatloaf_candidate.py`: independent image generation
  checks partition geometry before replacing the local app and bootloader.

No release/merge/push to stable. No launcher UI activation. Ordinary SRQ
notification and genuine shift clock are distinct. Future launcher UX
must retain native profiles, show explicit separate backend and capability
status, gate fast serial by real firmware support, and report unsupported
settings clearly. Verify full candidate directory/PRG loads at both clocks,
then ML: and PTERM with genuine fast serial; test sustained terminal
bidirectionality and resets. The private 2 MHz R49 calibration is
diagnostic only; production clock selection requires a supported solution.

### Verified fast reads and fast filename writes

The startup epoch for the locally built candidate needed the same explicit
pre-guest TimeClaim settlement already required for the Wi-Fi experiment.
An un-settled 8 MHz run was rejected on its very first grant (437 ns beyond
the expected end); the settled rerun preserved the 125 ns strict bound and
zero loss audit. Both standard directory and exact WEDGE LOAD passed at
both X16 clocks, using the private calibrated R49 at 2 MHz. No arbitrary
time stretching or dropped edges.

The first complete fast guest status received 13 actual firmware bytes at
both 2 and 8 MHz, with exactly 208 firmware SRQ edges. The stock firmware
negative control at both clocks sent the same accurate host preamble but
timed out on SR instead of fabricating or accepting slow bytes. The initial
fast LISTEN test showed the response was mistakenly located in the ATN byte
receiver. Source fix `9a6e401b` moves the eight-zero-clock acknowledgment
into the actual data receive path. Complete 160 MHz image built successfully
and passed:

- Real independent master: fast status, fast OPEN filename sends for "$"
  and "WEDGE", full root directory (671 bytes / 21 records), all 297 WEDGE
  bytes, then ordinary IEC fallback. TX=6 and RX=999 fast bytes; actual
  within-byte SRQ half-periods 3,938..7,588 ns. WEDGE transaction 0.140s
  virtual / 6.12s wall over the native TCP reference. Not U0 block commands.
- Actual guest, fast data using standard KERNAL OPEN filename and explicit
  research VIA shift driver (not a replacement for stock KERNAL LOAD):
  exact PRG and directory at both clock speeds. Fixed diagnostic RAM capture
  after completion, no file data injected. 4,752 SRQ edges for 297 PRG bytes;
  SHA-256 `566099b5d4ebac4ebf480062728f64d6ec7bb00a7fd4f07434ac124528776301`.
  Directory 10,736 SRQ edges for 671 bytes / 21 records.

Measured actual firmware SRQ payload span, first-to-last edge, corrected image:

| X16 CPU | WEDGE virtual | WEDGE wall | root directory virtual | root directory wall |
|---|---:|---:|---:|---:|
| 2 MHz | 43.003 ms | 436.528 ms | 727.315 ms | 7,880.039 ms |
| 8 MHz | 34.869 ms | 559.274 ms | 709.962 ms | 8,942.428 ms |

These are payload spans only; firmware boot, BASIC diagnostic staging,
standard OPEN addressing and final close are extra. Not globally real-time.
The guest initially used an inappropriately short one-T2-underflow readiness
deadline and truncated directory records; the bounded 512 ms virtual
readiness timeout now passes at both speeds without relaxing bit/edge timing.

Cold root listing trace exposed a 485.402 ms **virtual** stall before byte
638 (free-space footer); 19 inter-record gaps >1 ms total 634.328 ms of
709.958 ms span. Firmware source confirms the footer uses getAvailableSpace,
whose first call invokes a full LittleFS allocation traversal. The existing
60-second cache means subsequent listings can avoid the scan. Performance
candidate `research/x16-fast-serial-warm` /`56e4f2bc` primes real metadata
before starting IEC and avoids unnecessary allocation traversal for a
total-capacity-only query. It moves cold work into startup (not a fake free
space value or proven end-to-end speedup); not built/verified yet. The
standalone compile attempt lacked the PlatformIO include paths. Idle-only
candidate with corrected LISTEN: `246995e9`; not yet full built.

An 80 MHz ESP32 build (real supported CPU configuration, not grant scaling)
has started after the corrected 160 MHz candidate passed. It tests X16
2/8 separately. The scoped network tests now include real fast serial
ML:X16DEMO64 guest directory and ordinary PTERM SRQ regression for the
corrected firmware. True PTERM fast-session support will need a fast-aware
guest/driver. No success claimed for running tests. Native remains the
released/default path.
