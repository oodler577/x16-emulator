R49 Serial/Network Overlay 0.4.0 for Windows x64 and Linux x86-64. Thanks to [Andrew Gillham](https://github.com/gillham) for the Calypso fixes and ZiModem command-mode networking.

- TexElec: up to 8 simultaneous command-mode connections, ATC selection/open, ATT payloads, ATH close, packet reception and ATF3 XON pull mode. Existing ATD stream mode and downloads remain supported.
- ATT collects the entire requested serial payload before attempting a network write; incomplete input times out without sending the partial payload. OK acknowledges the attempted write, not guaranteed remote delivery.
- Includes the 0.3.1 Calypso refused-connection status and POSIX SIGPIPE fixes.
- No IEC changes. The optional hexadecimal I/O address for -serialcard remains supported (default 9FE0).

Install the full Windows ZIP over a clean R49 copy; retain its rom.bin and the overlay DLLs and CA bundle. On Linux extract the tarball into a fresh directory and add the R49 ROM. Enable -serialcard, -calypsocard, or both.

CI gates publication on Windows and Linux UART, modem, TCP, Calypso, Gopher and pinned Gillham guest tests. The reviewed multi-socket build completed a 30-minute Linux guest soak with 32,591 successful cycles and zero failures. Physical hardware and macOS release validation remain pending.

[Changes since 0.3.1](https://github.com/oodler577/x16-emulator/compare/serial-network-v0.3.1...serial-network-v0.4.0)
