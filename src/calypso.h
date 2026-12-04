// Calypso network peripheral. BSD-2-Clause, see LICENSE.
#ifndef X16_CALYPSO_H
#define X16_CALYPSO_H

#include <stdbool.h>
#include <stdint.h>

extern bool calypso_enabled;
bool calypso_enable(void);
void calypso_reset(void);
void calypso_close(void);
void calypso_deselect(void);
uint8_t calypso_transfer(uint8_t value);

#endif
