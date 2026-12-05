This R49 overlay adds Calypso networking to the existing TexElec serial/network emulation for Windows x64 and Linux x86-64.

- Use `-calypsocard` for Calypso over VERA SPI. Guest software needs its Calypso driver.
- Use `-serialcard` for TexElec UART and ZiModem-style TCP. Both options can be enabled together. Choose the card or driver appropriate to the guest application.
- The TexElec modem also accepts the dialing syntax used by the GEOS terminal.

On Windows, extract the entire ZIP over a copy of a clean R49 installation and keep its `rom.bin`. Keep the supplied DLLs beside `x16emu.exe`. On Linux, extract the tarball and add the R49 ROM. The overlay archives and SHA-256 checksums are below.

Native Windows and Linux CI cover the serial-card TCP path, the Calypso driver path, and starting the emulator with both cards enabled. The Windows package is also tested after extraction with MSYS2 off PATH.

[Changes since 0.2.1](https://github.com/oodler577/x16-emulator/compare/serial-network-v0.2.1...serial-network-v0.3.0)
