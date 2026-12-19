This patch updates the Commander X16 R49 serial/network overlay for **Windows x64 and Linux x86-64**. Thanks to [Gillham](https://github.com/gillham) for [PR #1](https://github.com/oodler577/x16-emulator/pull/1).

### Fixes

- With `-calypsocard`, a refused TCP connection now reports `$24`, matching Calypso firmware 9.3 and later. The status survives a close and clears when the slot opens again. Other connection failures still report `$E4`.
- On POSIX hosts, a send to a peer that reset the connection could terminate the emulator with `SIGPIPE`. The network bridge now handles the failed send without terminating the emulator. Gillham reported this on macOS.

### Installation

Use the full Windows ZIP over a clean copy of R49, keeping the supplied DLLs and CA bundle beside `x16emu.exe`. On Linux, extract the tarball into a fresh directory and see `README-FIRST.txt` for runtime dependencies. Supply your existing R49 `rom.bin` on either platform.

Use `-calypsocard` with the guest Calypso driver, `-serialcard` for TexElec, or both together. The bundled Gopher demo uses TexElec. This release leaves the ZiModem command set unchanged.

### Verification

Windows and Linux CI check the refused-connection status before and after close with the stock Calypso driver, both alone and alongside TexElec in either flag order. CI also exercises UART, modem protocols, TCP and the Gopher demo. The Windows test launches the extracted package with MSYS2 off PATH.

[Changes since 0.3.0](https://github.com/oodler577/x16-emulator/compare/serial-network-v0.3.0...serial-network-v0.3.1)
