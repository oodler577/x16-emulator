// SPDX-License-Identifier: BSD-2-Clause
#ifndef MEATLOAF_NETWORK_H
#define MEATLOAF_NETWORK_H
#include <stdbool.h>
#include <stdint.h>
void ml_net_reset(void);
void ml_net_shutdown(void);
void ml_net_tick(void);
void ml_net_open(unsigned channel, const char *name);
void ml_net_close(unsigned channel);
bool ml_net_write(unsigned channel, uint8_t byte);
void ml_net_end_write(unsigned channel);
void ml_net_begin_talk(unsigned channel);
int ml_net_peek(unsigned channel, uint8_t *byte, bool *last);
void ml_net_consume(unsigned channel);
#endif
