#!/usr/bin/env python3
"""Extract the stock NET.BIN from a pinned RetroRemake firmware image."""
import hashlib
from pathlib import Path
from urllib.request import urlopen

from test_emulator_calypso import NET_BIN_SHA256

commit = "1d1538f644363069590693f1578ae1ddb7314520"
url = f"https://raw.githubusercontent.com/RetroRemake/Calypso_Update/{commit}/x16_esp_fw.bin"
with urlopen(url, timeout=45) as response:
    firmware = response.read()
# This firmware embeds the release-9 driver verbatim at this file offset.
offset, size = 133208, 1618
driver = firmware[offset:offset + size]
if hashlib.sha256(driver).hexdigest() != NET_BIN_SHA256:
    raise SystemExit("stock Calypso NET.BIN checksum mismatch")
target = Path("build/calypso-net.bin")
target.parent.mkdir(exist_ok=True)
target.write_bytes(driver)
print(f"Fetched verified stock NET.BIN ({len(driver)} bytes)")
