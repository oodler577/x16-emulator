# Meatloaf X16 terminal

PTERM-X16.PRG is an original small X16 PETSCII terminal using IEC network
device 16, channel 2. It is designed around the public Meatloaf network
protocol. The existing upstream ML:PTERM program is for the C64.

Run the overlay with:

    x16emu -meatloaf -meatloaf-network -iec-srq

Load and run PTERM-X16.PRG from the working folder or via device 10 with
an explicit local root. Enter a TCP://host:port or TELNET://host:port URL
for a service you trust. F1 disconnects. The screen uses PETSCII. Polling
works when SRQ is off; SRQ is a receive notification, not burst serial.

Build with cc65 (tested cl65 V2.18, Debian/Ubuntu package 2.19-1):

    cl65 -t cx16 -Oirs -o PTERM-X16.PRG pterm-x16.c

The terminal is an initial compatibility client. It has no file transfer,
dialing directory, ANSI terminal parser or real-hardware validation.
