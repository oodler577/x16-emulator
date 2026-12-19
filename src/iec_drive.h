// SPDX-License-Identifier: BSD-2-Clause
#ifndef IEC_DRIVE_H
#define IEC_DRIVE_H

#include <stdbool.h>

bool iec_attach(const char *model, unsigned unit, const char *rom, const char *image);
void iec_set_writeback(const char *path);
bool iec_drive_close(void);
void iec_drive_reset(void);
void iec_drive_tick(void);

#endif
