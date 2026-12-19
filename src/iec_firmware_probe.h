// SPDX-License-Identifier: BSD-2-Clause
#pragma once
#include <stdbool.h>
bool iec_firmware_probe_attach(void);
void iec_firmware_probe_step(unsigned clocks, unsigned host_mhz);
void iec_firmware_probe_before_read(void);
void iec_firmware_probe_reset(void);
