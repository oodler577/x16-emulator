// SPDX-License-Identifier: BSD-2-Clause
#ifndef IEC_BUS_H
#define IEC_BUS_H

#include <stdbool.h>

// Every peripheral owns its open-collector outputs. True means released,
// never actively driven high. Resolution includes the host VIA outputs.
typedef enum {
    IEC_BUS_1541,
    IEC_BUS_MEATLOAF,
#ifdef FIRMWARE_IEC_RESEARCH
    IEC_BUS_FIRMWARE_PROBE,
#endif
    IEC_BUS_COUNT
} iec_endpoint;

extern bool iec_enabled;
extern bool iec_srq_enabled;
bool iec_bus_read_srq(void);
#ifdef FIRMWARE_IEC_RESEARCH_NODE
extern bool iec_burst_enabled;
bool iec_bus_host_srq(void);
bool iec_bus_host_data(void);
void iec_bus_host_serial(bool srq_released, bool data_released);
void iec_bus_srq_sample(iec_endpoint endpoint, bool released, bool data_released);
#endif
void iec_bus_srq(iec_endpoint endpoint, bool released);
bool iec_bus_register(iec_endpoint endpoint);
bool iec_bus_present(iec_endpoint endpoint);
void iec_bus_lines(iec_endpoint endpoint, bool clk_released, bool data_released);
bool iec_open_trace(const char *path);
void iec_reset(void);
void iec_step(unsigned clocks, unsigned host_mhz);
bool iec_close(void);

#endif
