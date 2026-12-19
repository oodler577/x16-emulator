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
