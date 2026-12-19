#!/usr/bin/env python3
"""Run a real R49 KERNAL and a locally supplied 1541 DOS ROM over IEC."""
import argparse
import os
from pathlib import Path
import signal
import struct
import subprocess
import tempfile
import time


def marker(text):
    line = bytes((0x99, 34)) + text.encode("ascii") + bytes((34, 0))
    return struct.pack("<HHH", 0x0801, 0x0805 + len(line), 10) + line + b"\0\0"


def run(args, work, options, commands, expected, graceful=False):
    script, log = work / "test.bas", work / "guest.log"
    script.write_bytes(commands.encode("ascii"))  # KERNAL paste expects one newline per command
    env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
    with log.open("wb") as out:
        child = subprocess.Popen([args.emulator, "-rom", args.rom, "-warp",
                                  "-echo", "raw", "-sound", "none", "-bas", str(script),
                                  *options], env=env, cwd=work, stdout=out, stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + 35
        while not all(item in log.read_bytes() for item in expected):
            if child.poll() is not None or time.monotonic() >= deadline:
                raise AssertionError(log.read_bytes()[-2500:])
            time.sleep(0.05)
        if graceful:
            child.send_signal(signal.SIGTERM)
            assert child.wait(timeout=6) == 0, log.read_bytes()[-2500:]
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser()
    for name in ("emulator", "rom", "drive-rom"):
        parser.add_argument("--" + name, required=True, type=lambda value: str(Path(value).resolve()))
    parser.add_argument("--model", choices=("1541", "1541-II"), default="1541")
    parser.add_argument("--mtools", type=Path, default=Path("/usr/bin"))
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="x16-iec-") as tmp:
        work = Path(tmp)
        iec_bytes = marker("IEC-DRIVE-MARKER")
        (work / "marker.prg").write_bytes(iec_bytes)
        subprocess.run(["c1541", "-format", "iec,aa", "d64", "test.d64",
                        "-write", "marker.prg", "marker"], cwd=work, check=True)
        image = work / "test.d64"
        original = image.read_bytes()
        drive = ["-iec", "9", args.model, args.drive_rom, str(image)]
        warm = "FOR I=1 TO 18000:NEXT\n"
        for mhz in ("2", "8"):
            trace = work / (mhz + ".csv")
            run(args, work, drive + ["-mhz", mhz, "-iec-trace", str(trace)],
                warm + 'LOAD"MARKER",9\nRUN\n', [b"IEC-DRIVE-MARKER"])
            lines = trace.read_text().splitlines()
            assert len(lines) > 100, lines
            assert any(line.split(",")[1] == "0" for line in lines[1:])
            print(f"ok - {args.model} loads a D64 through IEC at {mhz} MHz", flush=True)

        if args.model == "1541":
            first_byte = Path(args.drive_rom).read_bytes()[0]
            run(args, work, drive + ["-mhz", "2"],
                '10 FOR I=1 TO 18000:NEXT\n'
                '20 OPEN 15,9,15\n'
                '30 PRINT#15,"M-R"+CHR$(0)+CHR$(192)+CHR$(1);\n'
                '40 GET#15,A$:PRINT "DRIVE ROM BYTE";ASC(A$+CHR$(0)):CLOSE 15\nRUN\n',
                [f"DRIVE ROM BYTE {first_byte}\x1d".encode()])
            print("ok - DOS channel 15 reads the first byte of the selected drive ROM", flush=True)

        # Give the VERA SD and the floppy the same filename with distinct PRG contents.
        fat = work / "sd.img"
        with fat.open("wb") as file:
            file.truncate(41 * 1024 * 1024)
            file.seek(446)
            file.write(bytes.fromhex("002021000cfeffff") + struct.pack("<II", 2048, 81920))
            file.seek(510)
            file.write(b"\x55\xaa")
        subprocess.run(["mkfs.fat", "-F", "32", "--offset=2048", fat, "40960"], check=True)
        local = work / "MARKER"
        local.write_bytes(marker("VERA-SD-MARKER"))
        subprocess.run([args.mtools / "mcopy", "-i", str(fat) + "@@1048576", local, "::"], check=True)
        run(args, work, drive + ["-mhz", "2", "-sdcard", str(fat), "-serialcard", "-calypsocard"],
            warm + 'LOAD"MARKER",8\nRUN\nLOAD"MARKER",9\nRUN\n',
            [b"VERA-SD-MARKER", b"IEC-DRIVE-MARKER"])
        print("ok - VERA SD 8 and IEC 9 return distinct bytes with both network cards enabled", flush=True)

        run(args, work, drive + ["-mhz", "2"],
            warm + 'LOAD"MARKER",9\nSAVE"PROTECTED",9\nLOAD"PROTECTED",9\n',
            [b"FILE NOT FOUND"])
        assert image.read_bytes() == original
        print("ok - write-protected mount does not create a file", flush=True)

        run(args, work, drive + ["-mhz", "2", "-iec-writeback", "saved.d64"],
            warm + 'LOAD"MARKER",9\nSAVE"COPY",9\nPRINT"WRITEBACK-READY"\n',
            [b"WRITEBACK-READY"], graceful=True)
        subprocess.run(["c1541", "-attach", "saved.d64", "-read", "copy", "copy.prg"],
                       cwd=work, check=True)
        assert (work / "copy.prg").read_bytes() == iec_bytes
        assert image.read_bytes() == original
        print("ok - SAVE persists byte-for-byte in the separate D64 copy", flush=True)


if __name__ == "__main__":
    main()
