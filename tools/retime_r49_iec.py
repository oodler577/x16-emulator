#!/usr/bin/env python3
"""Generate a private 2 MHz IEC-timing copy of the exact official R49 ROM.

Only four immediate operands in bank 0 change. Never modify the input or
apply to an unknown ROM. This is an opt-in research diagnostic, not a
replacement ROM, and does not change the actual firmware image.
"""
import argparse
import hashlib
from pathlib import Path

R49_SHA256 = "b81654cc8c87ed96e3ffc7c8e7c312c9f3b7b870c7bb34de61e61eac931b819a"
# kernal/cbm/serial.s at X16Community/x16-rom r49 (ac5356c5).
# mhz=8 in kernal/declare.s is an assembly/link-time constant. The bank 0
# address is offset + $C000. Validate the full instruction sequence and hash.
# (bank 0 opcode address, expected sequence, operand index, 2 MHz value)
PATCHES = (
    (0xDA47, bytes.fromhex("A9 20 8D 09 9F AD 0D 9F 29 20"), 1, 0x08), # isour frame timeout
    (0xDADE, bytes.fromhex("A9 08 8D 09 9F 20 59 DB AD 0D 9F"), 1, 0x02), # eoiacp
    (0xDB75, bytes.fromhex("A9 20 8D 09 9F AD 0D 9F 29 20 F0 F9 60"), 1, 0x08), # w1ms
    (0xDB82, bytes.fromhex("DA A2 60 CA D0 FD 3A D0 F8 FA 60"), 2, 0x18), # serial_delay
)


def retime(source: Path, destination: Path):
    original = source.read_bytes()
    if hashlib.sha256(original).hexdigest() != R49_SHA256:
        raise ValueError("The 2 MHz IEC timing patch requires the exact hash-pinned official R49 ROM")
    patched = bytearray(original)
    for addr, signature, operand, value in PATCHES:
        offset = addr - 0xC000
        if original[offset:offset+len(signature)] != signature:
            raise ValueError(f"R49 instruction mismatch at bank 0 address {addr:04X}")
        patched[offset+operand] = value
    # Exclusive creation protects the original and existing outputs.
    with destination.open("xb") as out:
        out.write(patched)
    digest = hashlib.sha256(patched).hexdigest()
    print(f"R49 2 MHz IEC-only ROM copy: {len(PATCHES)} operands, SHA-256 {digest}", flush=True)
    return digest


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("destination", type=Path)
    a = p.parse_args()
    retime(a.source, a.destination)
