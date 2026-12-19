// SPDX-License-Identifier: BSD-2-Clause
#ifndef MEATLOAF_DEVICE_H
#define MEATLOAF_DEVICE_H
#include <stdbool.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

extern bool meatloaf_network_enabled;
bool meatloaf_attach(unsigned unit, const char *root, const char *url, bool readonly);
void meatloaf_reset(void);
void meatloaf_tick(void);
bool meatloaf_close(void);

// Application-side channel interface used by the IEC bit-level responder.
// 0 = waiting for a worker, 1 = one byte available, -1 = no data/error.
bool meatloaf_backend_start(const char *root, const char *url, bool readonly);
void meatloaf_backend_reset(void);
bool meatloaf_backend_shutdown(void);
void meatloaf_open_channel(unsigned channel, const char *name);
void meatloaf_close_channel(unsigned channel);
void meatloaf_write_byte(unsigned channel, uint8_t byte);
void meatloaf_end_write(unsigned channel);
int meatloaf_peek_byte(unsigned channel, uint8_t *byte, bool *last);
void meatloaf_consume_byte(unsigned channel);

#ifdef __cplusplus
}
#endif
#endif
