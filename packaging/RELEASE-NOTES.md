R49 Serial/Network Overlay 0.6.0 for Windows x64 and Linux x86-64.

- Stable native compatibility overlay; actual ESP32 firmware emulation is a separate experimental runtime in X16 For All Time.
- Retains overlay 0.5.0, including Andrew Gillham's multi-connection modem
  updates, optional hexadecimal -serialcard base address, port B, and Calypso.
- New experimental standard IEC bus with independent open-collector endpoints.
  Attach a locally supplied Commodore 1541/1541-II DOS ROM and D64 image with
  -iec; attach a native Meatloaf compatibility device with -meatloaf.
  Use unique device IDs (SD/HostFS typically 8, 1541 9, Meatloaf 10).
- Native Meatloaf supports local file and HTTP(S) LOAD/SAVE, explicit
  GET/HEAD/POST/PUT, header and body commands, response status and raw bytes.
  Reference: official Meatloaf S3 Pro 1.4.985e6f45, build 20261219.00.
  This is not an ESP32 firmware runtime.
- ML: short-code resolution in startup URLs, CD and direct LOAD.
- Windows native Meatloaf uses the portable CA bundle for both HTTPS requests
  and official ML: short-code resolution. TLS certificate verification remains enabled.
  The portable package is tested against live HTTP/HTTPS/ML PRG loads and subsequent
  loads after a PETSGI mount at 2 and 8 MHz.
- Optional IEC SRQ line connected to VIA1 CB1. Native IEC device 16
  supports TCP, basic Telnet and connected UDP; includes PTERM-X16.PRG,
  an X16-native terminal using IRQ notification and fallback polling.
- Original firmware S3 Pro boot and IEC ATN acknowledgment verified in
  a standalone Linux probe. Integrated runtime firmware and 1571 burst
  transfers are not implemented in this native overlay.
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

[Changes since 0.5.0](https://github.com/oodler577/x16-emulator/compare/serial-network-v0.5.0...serial-network-v0.6.0)
