// SPDX-License-Identifier: BSD-2-Clause
#define _POSIX_C_SOURCE 200809L
// Research builds only: deterministic, polled standard IEC reference.
// No sockets or firmware process management in the X16 emulator.
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <inttypes.h>
#ifndef _WIN32
#include <sys/stat.h>
#endif
#include "iec_bus.h"
#include "iec_firmware_probe.h"
#include "serial.h"

#ifndef _WIN32
static FILE *request, *response;
#endif
static bool active;
#ifdef FIRMWARE_IEC_RESEARCH_NODE
static bool srq_released = true;
#endif
static unsigned last_lines = 7;
static uint64_t elapsed_ns;
#ifdef FIRMWARE_IEC_RESEARCH_NODE
static iec_firmware_exchange_fn callback;
void iec_firmware_probe_set_callback(iec_firmware_exchange_fn fn) { callback = fn; }
#endif

#ifndef _WIN32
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
#endif

static void fail(void) {
    fputs("Firmware research IEC: controller disconnected or malformed response.\n", stderr);
    exit(1);
}

bool iec_firmware_probe_attach(void) {
    // The in-process endpoint requires an explicitly registered callback.
#ifdef FIRMWARE_IEC_RESEARCH_NODE
    if (callback) { iec_enabled = true; return iec_bus_register(IEC_BUS_FIRMWARE_PROBE); }
#endif
#ifndef _WIN32
    // The legacy pipe endpoint remains supervised and headless only.
    const char *driver = getenv("SDL_VIDEODRIVER");
    if (!driver || strcmp(driver, "dummy") != 0) return false;
    request = open_pipe("X16_RESEARCH_IEC_TX_FD", "w");
    response = open_pipe("X16_RESEARCH_IEC_RX_FD", "r");
    if (!request || !response) return false;
    return iec_bus_register(IEC_BUS_FIRMWARE_PROBE);
#else
    return false;
#endif
}

// Wire levels: bit 2 ATN, bit 1 CLK, bit 0 DATA, 1 = released.
// Grant elapsed virtual time with previous inputs; apply new host drive
// levels at the instruction boundary. Return firmware CLK/DATA outputs.
static void exchange(unsigned levels) {
    unsigned inputs;
#ifdef FIRMWARE_IEC_RESEARCH_NODE
    if (callback) {
        if (!callback(elapsed_ns, levels, &inputs) || (!iec_burst_enabled && inputs > 65535) ||
            (!iec_srq_enabled && inputs > 3)) fail();
        // Counted alternating SRQ edges are for CB1 notification only. The
        // VIA latches each edge, including a complete pulse in one grant;
        // this is not a CBM burst shifter or sub-instruction DATA latch.
        if (iec_burst_enabled) {
            unsigned n = (inputs >> 2) & 15u, packed = inputs >> 6;
            if (n > 12 || (packed >> (2*n))) fail();
            for (unsigned j=0; j<n; ++j, packed >>= 2) {
                bool edge = (packed & 1) != 0;
                if (edge == srq_released) fail();
                srq_released = edge;
                iec_bus_srq_sample(IEC_BUS_FIRMWARE_PROBE, edge, (packed & 2) != 0);
            }
        } else for (unsigned n = inputs >> 2; n; --n) {
            srq_released = !srq_released;
            iec_bus_srq(IEC_BUS_FIRMWARE_PROBE, srq_released);
        }
    } else
#endif
#ifdef _WIN32
    { fail(); return; } // Windows only supports the direct Node callback.
#else
    if (fprintf(request, "%" PRIu64 " %u\n", elapsed_ns, levels) < 0 ||
        fflush(request) || fscanf(response, "%u", &inputs) != 1 ||
        inputs > 3) fail();
#endif
    elapsed_ns = 0;
    last_lines = levels;
    iec_bus_lines(IEC_BUS_FIRMWARE_PROBE, (inputs & 2) != 0, (inputs & 1) != 0);
}

void iec_firmware_probe_step(unsigned clocks, unsigned host_mhz) {
#ifdef _WIN32
    if (!callback) return;
#elif defined(FIRMWARE_IEC_RESEARCH_NODE)
    if (!request && !callback) return;
#else
    if (!request) return;
#endif
    unsigned levels = (!serial_port.in.atn << 2) |
                      (serial_port.in.clk << 1) | serial_port.in.data;
#ifdef FIRMWARE_IEC_RESEARCH_NODE
    if (iec_burst_enabled) {
        levels = (levels & ~1u) | (serial_port.in.data && iec_bus_host_data());
        if (iec_bus_host_srq()) levels |= 8;
    }
#endif
    if (!active) {
#ifdef FIRMWARE_IEC_RESEARCH_NODE
        if ((levels & 4) && (!iec_burst_enabled || (levels & 8))) return;
#else
        if (levels & 4) return;
#endif
        active = true;
        exchange(levels);
        return;
    }
    // Research accepts exactly 2 or 8 MHz, both integral ns/cycle.
    elapsed_ns += (uint64_t)clocks * (1000 / host_mhz);
    if (levels != last_lines
#ifdef FIRMWARE_IEC_RESEARCH_NODE
        || (iec_srq_enabled && elapsed_ns >= 2000)
#endif
    ) exchange(levels);
}

void iec_firmware_probe_before_read(void) {
    if (active && elapsed_ns) exchange(last_lines);
}

void iec_firmware_probe_reset(void) {
    if (active) {
        fputs("Firmware research IEC: Guest reset after IEC activation is not supported in this preview; relaunch the firmware session.\n", stderr);
        exit(1);
    }
    last_lines = 7;
#ifdef FIRMWARE_IEC_RESEARCH_NODE
    if (iec_burst_enabled) last_lines |= 8;
#endif
    elapsed_ns = 0;
#ifdef FIRMWARE_IEC_RESEARCH_NODE
    srq_released = true;
#endif
}
