// SPDX-License-Identifier: BSD-2-Clause
#include <stdint.h>
#include <stdio.h>
#include <inttypes.h>
#include "iec_bus.h"
#include "iec_drive.h"
#include "meatloaf_device.h"
#include "serial.h"
#include "via.h"
#ifdef FIRMWARE_IEC_RESEARCH
#include "iec_firmware_probe.h"
#endif

bool iec_enabled, iec_srq_enabled;
static bool srq_high = true;
#ifdef FIRMWARE_IEC_RESEARCH_NODE
bool iec_burst_enabled;
static bool host_srq = true, host_data = true;
bool iec_bus_host_srq(void) { return host_srq; }
bool iec_bus_host_data(void) { return host_data; }
#endif
static struct {
    bool registered, clk, data, srq;
} endpoints[IEC_BUS_COUNT];
static FILE *trace;
static uint64_t trace_cycles;
static unsigned last_lines, cycle_credit;

static void resolve(void)
{
    bool clk = true, data = true, srq = true;
    for (unsigned i = 0; i < IEC_BUS_COUNT; i++) {
        if (endpoints[i].registered) {
            clk &= endpoints[i].clk;
            data &= endpoints[i].data;
            srq &= endpoints[i].srq;
        }
    }
    // serial_port represents the VIA's host side and the aggregate bus.
    // The legacy "-serial" responder is mutually exclusive with this bus.
#ifdef FIRMWARE_IEC_RESEARCH_NODE
    if (iec_burst_enabled) {
        data &= host_data;
        srq &= host_srq;
    }
#endif
    serial_port.out.clk = clk;
    serial_port.out.data = data;
    srq = !iec_srq_enabled || srq;
    if (srq != srq_high) {
        srq_high = srq;
        // Latch the edge immediately, including a complete pulse within one
        // host CPU instruction. The CPU services IRQ at its usual boundary.
        via1_set_cb1(srq);
    }
}

#ifdef FIRMWARE_IEC_RESEARCH_NODE
void iec_bus_host_serial(bool srq_released, bool data_released)
{
    if (host_srq == srq_released && host_data == data_released) return;
    host_srq = srq_released;
    host_data = data_released;
    resolve();
}

void iec_bus_srq_sample(iec_endpoint endpoint, bool released, bool data_released)
{
    if (!iec_bus_present(endpoint)) return;
    // Apply DATA *at this edge*, then restore the final GPIO levels in
    // the bridge caller after replaying all ordered edges.
    endpoints[endpoint].data = data_released;
    endpoints[endpoint].srq = released;
    resolve();
}
#endif

bool iec_bus_register(iec_endpoint endpoint)
{
    if ((unsigned)endpoint >= IEC_BUS_COUNT || endpoints[endpoint].registered)
        return false;
    endpoints[endpoint].registered = true;
    endpoints[endpoint].clk = endpoints[endpoint].data = endpoints[endpoint].srq = true;
    iec_enabled = true;
    resolve();
    return true;
}

bool iec_bus_present(iec_endpoint endpoint)
{
    return (unsigned)endpoint < IEC_BUS_COUNT && endpoints[endpoint].registered;
}

void iec_bus_lines(iec_endpoint endpoint, bool clk_released, bool data_released)
{
    if (!iec_bus_present(endpoint)) return;
    if (endpoints[endpoint].clk == clk_released &&
        endpoints[endpoint].data == data_released) return;
    endpoints[endpoint].clk = clk_released;
    endpoints[endpoint].data = data_released;
    resolve();
}

bool iec_bus_read_srq(void) { return srq_high; }

void iec_bus_srq(iec_endpoint endpoint, bool released)
{
    if (!iec_bus_present(endpoint) || endpoints[endpoint].srq == released) return;
    endpoints[endpoint].srq = released;
    resolve();
}

bool iec_open_trace(const char *path)
{
    trace = fopen(path, "wx");
    if (!trace) {
        perror(path);
        return false;
    }
    setvbuf(trace, NULL, _IOLBF, 0);
    last_lines = 0xff;
    fputs("x16_cycles,atn,clk,data,reset,srq\n", trace);
    return true;
}

static void trace_bus(uint64_t timestamp)
{
    if (!trace) return;
    unsigned lines = (srq_high << 3) | (!serial_port.in.atn << 2) |
                     (serial_port_read_clk() << 1) | serial_port_read_data();
    if (lines == last_lines) return;
    last_lines = lines;
    fprintf(trace, "%" PRIu64 ",%u,%u,%u,1,%u\n", timestamp,
            (lines >> 2) & 1, (lines >> 1) & 1, lines & 1, (lines >> 3) & 1);
}

void iec_reset(void)
{
    if (!iec_enabled) return;
    if (trace) fprintf(trace, "%" PRIu64 ",1,1,1,0,1\n", trace_cycles);
    last_lines = 0xff;
    cycle_credit = 0;
    for (unsigned i = 0; i < IEC_BUS_COUNT; i++)
        endpoints[i].clk = endpoints[i].data = endpoints[i].srq = true;
#ifdef FIRMWARE_IEC_RESEARCH_NODE
    host_srq = host_data = true;
#endif
    serial_port.in.atn = 0;
    serial_port.in.clk = serial_port.in.data = 1;
    resolve();
    if (iec_bus_present(IEC_BUS_1541)) iec_drive_reset();
    if (iec_bus_present(IEC_BUS_MEATLOAF)) meatloaf_reset();
#ifdef FIRMWARE_IEC_RESEARCH
    if (iec_bus_present(IEC_BUS_FIRMWARE_PROBE)) iec_firmware_probe_reset();
#endif
}

void iec_step(unsigned clocks, unsigned host_mhz)
{
    if (!iec_enabled || !host_mhz) return;
    trace_bus(trace_cycles);
#ifdef FIRMWARE_IEC_RESEARCH
    if (iec_bus_present(IEC_BUS_FIRMWARE_PROBE)) iec_firmware_probe_step(clocks, host_mhz);
#endif
    cycle_credit += clocks;
    // IEC peripheral time is 1 MHz, independent of the X16 CPU setting.
    while (cycle_credit >= host_mhz) {
        cycle_credit -= host_mhz;
        if (iec_bus_present(IEC_BUS_1541)) iec_drive_tick();
        if (iec_bus_present(IEC_BUS_MEATLOAF)) meatloaf_tick();
        trace_bus(trace_cycles + clocks - cycle_credit);
    }
    trace_cycles += clocks;
}

bool iec_close(void)
{
    bool saved = !iec_bus_present(IEC_BUS_1541) || iec_drive_close();
    if (iec_bus_present(IEC_BUS_MEATLOAF) && !meatloaf_close()) saved = false;
    if (trace) {
        fclose(trace);
        trace = NULL;
    }
    for (unsigned i = 0; i < IEC_BUS_COUNT; i++) {
        endpoints[i].registered = false;
        endpoints[i].clk = endpoints[i].data = endpoints[i].srq = true;
    }
    resolve();
    iec_enabled = false;
    return saved;
}
