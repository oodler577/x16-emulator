This release updates the Commander X16 serial/network emulator overlay for **Windows x64 and Linux x86-64**. It uses the R49 ROM, which you supply separately.

### What changed

- Restored optimized builds on both platforms. The emulator now defers idle UART work and avoids taking the network mutex just to check connection state or transmit capacity.
- With `-serialcard` omitted, the emulator skips the serial update, interrupt, and expansion I/O function calls. Ordinary launches create no serial worker. Both `-serial2` and `-serial2-device` require an explicit `-serialcard`, in either argument order.
- The Windows ZIP now includes SDL3 when the bundled SDL2 compatibility library needs it. The full ZIP runs without MSYS2 on PATH.

### Install and run

On Windows, extract the entire ZIP over a copy of a clean R49 installation and keep its `rom.bin`. Keep the bundled DLLs and `curl-ca-bundle.crt` beside `x16emu.exe`. On Linux, extract the tarball into its own directory and add the R49 `rom.bin`. See `README-FIRST.txt` for Linux runtime packages.

For ordinary gameplay, start the emulator without `-serialcard`. In X16 For All Time, explicitly uncheck **Serial Card** for that launch. For networking, pass `-serialcard` or use the supplied network launch script. The ZIP and tarball also include the Gopher demo, the matching `x16net.bin`, and the Gopher launch scripts.

### Verification

Native Windows and Linux CI cover UART timing and flow control, modem protocols, byte-for-byte TCP echo, and the bundled Gopher demo. The Windows test also launches the extracted ZIP with MSYS2 off PATH. In repeated Linux VM runs of Rail Gunner and Christmas Pinball, we observed no gameplay slowdown with the card off against an equivalent upstream build. Gameplay frame pacing on a native Windows desktop was not measured.

[Setup and troubleshooting](https://github.com/oodler577/x16-emulator/wiki) · [Changes since 0.2.0](https://github.com/oodler577/x16-emulator/compare/serial-network-v0.2.0...serial-network-v0.2.1)
