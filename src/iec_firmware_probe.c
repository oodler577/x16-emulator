// SPDX-License-Identifier: BSD-2-Clause
#define _POSIX_C_SOURCE 200809L
// Research builds only: deterministic, polled standard IEC reference.
// No sockets or firmware process management in the X16 emulator.
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <inttypes.h>
#include <sys/stat.h>
#include "iec_bus.h"
#include "iec_firmware_probe.h"
#include "serial.h"

static FILE *request, *response;
static bool active;
static unsigned last_lines = 7;
static uint64_t elapsed_ns;

static FILE *open_pipe(const char *name, const char *mode) {
    const char *value = getenv(name);
    if (!value || !*value) return NULL;
    char *end;
    long fd = strtol(value, &end, 10);
    if (*end || fd < 3 || fd > 65535) return NULL;
    struct stat info;
    if (fstat((int)fd, &info) || !S_ISFIFO(info.st_mode)) return NULL;
    return fdopen((int)fd, mode);
}

static void fail(void) {
    fputs("Firmware research IEC: controller disconnected or malformed response.\n", stderr);
    exit(1);
}

bool iec_firmware_probe_attach(void) {
    // Only supervised dummy-video runs may attach this synchronous endpoint.
    const char *driver = getenv("SDL_VIDEODRIVER");
    if (!driver || strcmp(driver, "dummy") != 0) return false;
    request = open_pipe("X16_RESEARCH_IEC_TX_FD", "w");
    response = open_pipe("X16_RESEARCH_IEC_RX_FD", "r");
    if (!request || !response) return false;
    return iec_bus_register(IEC_BUS_FIRMWARE_PROBE);
}

// Wire levels: bit 2 ATN, bit 1 CLK, bit 0 DATA, 1 = released.
// Grant elapsed virtual time with previous inputs; apply new host drive
// levels at the instruction boundary. Return firmware CLK/DATA outputs.
static void exchange(unsigned levels) {
    unsigned inputs;
    if (fprintf(request, "%" PRIu64 " %u\n", elapsed_ns, levels) < 0 ||
        fflush(request) || fscanf(response, "%u", &inputs) != 1 ||
        inputs > 3) fail();
    elapsed_ns = 0;
    last_lines = levels;
    iec_bus_lines(IEC_BUS_FIRMWARE_PROBE, (inputs & 2) != 0, (inputs & 1) != 0);
}

void iec_firmware_probe_step(unsigned clocks, unsigned host_mhz) {
    if (!request) return;
    unsigned levels = (!serial_port.in.atn << 2) |
                      (serial_port.in.clk << 1) | serial_port.in.data;
    if (!active) {
        if (levels & 4) return; // explicit diagnostic starts with first attention
        active = true;
        exchange(levels);
        return;
    }
    // Research accepts exactly 2 or 8 MHz, both integral ns/cycle.
    elapsed_ns += (uint64_t)clocks * (1000 / host_mhz);
    if (levels != last_lines) exchange(levels);
}

void iec_firmware_probe_before_read(void) {
    if (active && elapsed_ns) exchange(last_lines);
}

void iec_firmware_probe_reset(void) {
    if (active) {
        fputs("Firmware research IEC: reset after activation is not implemented.\n", stderr);
        exit(1);
    }
    last_lines = 7;
    elapsed_ns = 0;
}
