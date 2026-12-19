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
