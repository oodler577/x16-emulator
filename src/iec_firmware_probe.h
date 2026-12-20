// SPDX-License-Identifier: BSD-2-Clause
#pragma once
#include <stdbool.h>
bool iec_firmware_probe_attach(void);
void iec_firmware_probe_step(unsigned clocks, unsigned host_mhz);
void iec_firmware_probe_before_read(void);
void iec_firmware_probe_reset(void);

#ifdef FIRMWARE_IEC_RESEARCH_NODE
#include <stdint.h>
typedef bool (*iec_firmware_exchange_fn)(uint64_t ns, unsigned outputs, unsigned *inputs);
void iec_firmware_probe_set_callback(iec_firmware_exchange_fn fn);
bool iec_firmware_node_echo(uint8_t c);
int x16_research_main(int argc, char **argv);
bool x16_research_slice(unsigned max_cycles);
int x16_research_close(void);
#endif
