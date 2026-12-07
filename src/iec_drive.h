// SPDX-License-Identifier: BSD-2-Clause
#ifndef IEC_DRIVE_H
#define IEC_DRIVE_H

#include <stdbool.h>

extern bool iec_enabled;
bool iec_attach(const char *model, unsigned unit, const char *rom, const char *image);
bool iec_open_trace(const char *path);
void iec_set_writeback(const char *path);
bool iec_close(void);
void iec_reset(void);
void iec_step(unsigned clocks, unsigned host_mhz);

#endif
