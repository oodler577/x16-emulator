# Commodore IEC disk drives in the R49 overlay

Use a locally supplied 16 KiB 1541 or 1541-II DOS ROM and a 35- or
40-track D64 sector image. The drive runs its own 1 MHz NMOS 6502 and
two 6522 VIAs. The X16 communicates with it through the IEC pins on
VIA1. The drive reads the mounted disk as a rotating GCR bit stream.

```text
x16emu -rom rom.bin -iec 9 1541 dos1541.rom tools.d64
x16emu -rom rom.bin -iec 9 1541-II dos1541ii.rom tools.d64 -iec-trace bus.csv
x16emu -rom rom.bin -sdcard sd.img -iec 9 1541 dos1541.rom tools.d64 -mhz 2 -iec-writeback tools-edited.d64
```

After the drive starts, use `LOAD"$",9` and `LIST` to see the
directory. Use `LOAD"PROGRAM",9` and `RUN` for an X16 program on the disk.
Allow the drive to finish its power-on self-test before starting an
automated load. The host CPU clock is set independently with `-mhz`.
Both ROM profiles loaded the test D64 at 2 and 8 MHz after the
drive was ready. Use 2 MHz for the reference test with stock R49.
At 8 MHz the stock R49/1541 combination produced a truncated SAVE (only
its two-byte load address), despite DOS reporting 00. The emulator now
rejects ROM-backed writeback unless the X16 clock is explicitly 2 MHz.
This does not affect Meatloaf writes, which were verified at both clocks.

- Use device 9 beside VERA SD or HostFS on device 8. The drive accepts
  device numbers 8–11. Device 8 requires removing the VERA SD image.
  A drive cannot use the same unit as an explicitly assigned HostFS or
  the HostFS used by `-prg` autoload.
- A disk is write-protected by default. `-iec-writeback` enables writes.
  Quit the emulator normally to save complete sectors to the specified
  new D64 file. The input D64 stays intact.
- The optional trace records low and high levels for ATN, CLK, DATA,
  RESET, and SRQ with timestamps in X16 CPU cycles. The 1541 family
  leaves SRQ high. The trace records the modeled reset assertion and
  release at the reset boundary.
- One ROM-backed drive can be attached per launch, alongside one native Meatloaf device. Reopen the emulator to mount a
  different image. This build implements standard single-sided D64
  without error tables. D71, D81, track images and live swaps are future
  work.
- `-serialcard` and `-calypsocard` can run alongside IEC. In this
  overlay, the Calypso device implements networking and has no DOS
  storage responder.
- An alternate 16 KiB drive ROM can be selected through the same ROM
  field. JiffyDOS drive ROM and X16-side fast-protocol tests need a
  locally supplied, compatible ROM pair.

The NMOS 6502 and VIA models come from
[floooh/chips](https://github.com/floooh/chips/tree/7ef8776f637a6424ac615da64de6b968b06de791)
under the [zlib license](src/extern/chips/LICENSE). Drive ROMs and the
X16 system ROM are supplied separately.

## Linux check with local drive ROMs

With `c1541`, `mkfs.fat` and mtools installed, run:

```sh
python3 tests/test_iec_drive.py --emulator build/x16emu \
  --rom /path/to/r49/rom.bin --drive-rom /path/to/dos1541.rom
```

Pass `--model 1541-II` and the corresponding ROM to test the second model.

## Native Meatloaf compatibility device (experimental)

    x16emu -meatloaf
    x16emu -meatloaf -meatloaf-device 10 -meatloaf-root ./files
    x16emu -meatloaf -meatloaf-url http://89.40.31.51/cgi-bin/x16/meatloaf/conference.cgi
    x16emu -iec 9 1541 dos1541.rom tools.d64 -meatloaf -serialcard -calypsocard

The native responder implements standard IEC attention, listen/talk,
EOI and secondary channels, with the host HTTP/filesystem work on a
separate worker. Default device 10 (configurable 8–15). Device 8 is
reserved by the VERA SD image or default HostFS while active. Choose a
different ID or disable HostFS deliberately; a PRG autoload needs HostFS.
Duplicate drive IDs and legacy experimental -serial are rejected. The
serial network and Calypso cards do not claim IEC IDs. The shared bus
resolves each device's open-collector CLK and DATA independently.

The compatibility reference is official Meatloaf S3 Pro 1.4.985e6f45,
build 20261219.00, source 985e6f4545fc98289f36b081fef7cc0890d374c8.
This is a native implementation; it does not run ESP32 firmware. No
firmware image is included. An actual alternate firmware runtime needs
ESP32-S3 peripheral, storage, Wi-Fi and IEC bridge emulation and is not
implemented. Selecting a .bin without that capability would be misleading.

- With an explicit local root, LOAD reads a bounded regular file and SAVE
  creates a new file (prefix @ explicitly permits replacement). No default
  host directory is exposed. The local directory uses standard PRG
  directory records. Relative files are scoped to the configured root;
  absolute paths, parent traversal and symbolic links are rejected. Use a
  dedicated trusted host folder, not a shared or concurrently edited tree.
- Direct HTTP(S) URLs or an initial HTTP directory are supported. A simple
  LOAD is GET; SAVE/ordinary write is raw POST on CLOSE. Local and HTTP
  binary streams retain all bytes including the PRG load address.
- OPEN with secondary address 2 (or another data channel) on HTTP accepts
  commands M GET/HEAD/POST/PUT, H/H+, B/B+, S, STATUS, R-H, R-B, C. Read the
  complete status including the last EOI byte, then select R-B for the raw
  body. JSON Pointer J, other network protocols, advanced drive DOS commands,
  firmware-specific graphics and complete PETSCII Unicode translation are
  outside the supported native subset.
- Network operations use libcurl with TLS verification, HTTP(S)-only
  protocols, 10-second timeout and 512 KiB request/response limits.
  Write requests do not follow redirects. Requests with old, invalid
  or unreachable resources report HTTP/IEC errors. No host credentials are
  supplied automatically. Guest software can contact network destinations
  permitted by the host; only run programs you trust.
- -meatloaf-readonly blocks local writes and explicit HTTP POST/PUT.
  It cannot guarantee a remote server's GET implementation is side-effect
  free. -iec-trace works with either or both drive types.
- The native mode is disabled unless requested and native builds only.

Stock R49 guest validation (Linux and CI Windows):
    
    python3 tests/test_meatloaf.py --emulator build/x16emu --rom /path/to/rom.bin

For 1541 coexistence, use a locally supplied drive DOS ROM, attach an
IEC D64 at device 9 and Meatloaf at 10. LOAD one distinct PRG from each
device then repeat the first LOAD. Linux tests succeeded at 2 and 8 MHz,
with both network cards enabled. The 1541 D64 source is never overwritten.
