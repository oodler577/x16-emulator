# Commodore IEC disk drives in the R49 overlay

Use a locally supplied 16 KiB 1541 or 1541-II DOS ROM and a 35- or
40-track D64 sector image. The drive runs its own 1 MHz NMOS 6502 and
two 6522 VIAs. The X16 communicates with it through the IEC pins on
VIA1. The drive reads the mounted disk as a rotating GCR bit stream.

```text
x16emu -rom rom.bin -iec 9 1541 dos1541.rom tools.d64
x16emu -rom rom.bin -iec 9 1541-II dos1541ii.rom tools.d64 -iec-trace bus.csv
x16emu -rom rom.bin -sdcard sd.img -iec 9 1541 dos1541.rom tools.d64 -iec-writeback tools-edited.d64
```

After the drive starts, use `LOAD"$",9` and `LIST` to see the
directory. Use `LOAD"PROGRAM",9` and `RUN` for an X16 program on the disk.
Allow the drive to finish its power-on self-test before starting an
automated load. The host CPU clock is set independently with `-mhz`.
Both ROM profiles loaded the test D64 at 2 and 8 MHz after the
drive was ready. Use 2 MHz for the reference test with stock R49.
At 8 MHz, a write sequence failed to create the requested file in a
comparison run even though the guest displayed DOS status 00. The
emulator uses the selected CPU clock for all runs.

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
- One drive can be attached per launch. Reopen the emulator to mount a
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
