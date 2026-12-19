R49 Serial/Network Overlay 0.5.0 for Windows x64 and Linux x86-64.

- Retains overlay 0.4.0, including Andrew Gillham's multi-connection modem
  updates, optional hexadecimal -serialcard base address, port B, and Calypso.
- New experimental standard IEC bus with independent open-collector endpoints.
  Attach a locally supplied Commodore 1541/1541-II DOS ROM and D64 image with
  -iec; attach a native Meatloaf compatibility device with -meatloaf.
  Use unique device IDs (SD/HostFS typically 8, 1541 9, Meatloaf 10).
- Native Meatloaf supports local file and HTTP(S) LOAD/SAVE, explicit
  GET/HEAD/POST/PUT, header and body commands, response status and raw bytes.
  Reference: official Meatloaf S3 Pro 1.4.985e6f45, build 20261219.00.
  This is not an ESP32 firmware runtime.
- Native binary LOAD/SAVE and HTTP POST/PUT passed real R49 guest tests at
  2 and 8 MHz on Linux and Windows. Coexisting 1541 and Meatloaf passed
  Linux tests at both clocks with serialcard and Calypso enabled.
- ROM-backed D64 input is write-protected by default. Writeback to a new
  D64 requires -mhz 2: stock R49 at 8 MHz produced a truncated file even
  when DOS reported success. Native Meatloaf writes are not restricted to
  2 MHz.
- No drive ROM, disk image, X16 ROM or Meatloaf firmware is distributed.
  See IEC.md for installation, compatible features, restrictions and tests.

Install the complete Windows ZIP over a clean R49 copy, retaining the
original rom.bin and all overlay DLLs and CA bundle. For Linux extract
the archive into a fresh directory and supply the matching R49 ROM.
Physical Meatloaf firmware and alternate ROM combinations remain unverified.

CI gates publication on Windows and Linux UART, modem, TCP, Calypso,
Meatloaf/IEC and Gopher tests, plus the pinned Gillham guest matrix.

[Changes since 0.4.0](https://github.com/oodler577/x16-emulator/compare/serial-network-v0.4.0...serial-network-v0.5.0)
