// SPDX-License-Identifier: BSD-2-Clause
#ifndef IEC_BURST_SHIFT_H
#define IEC_BURST_SHIFT_H
#include <stdbool.h>
#include <stdint.h>

// Research adapter for VIA1 CB1 (SRQ), CB2 (open-drain IEC DATA).
// W65C22 ACR mode 3 external-clock input, mode 5 T2-clocked output.
// The physical X16 CB2-to-DATA wiring is NOT implied by this model.
typedef struct {
    uint8_t byte, bits;
    unsigned half_period, until_edge;
    bool clock, data, active, complete, output;
} iec_burst_shift;

static inline void burst_stop(iec_burst_shift *s) {
    *s = (iec_burst_shift){.clock=true,.data=true};
}
static inline void burst_arm_input(iec_burst_shift *s) {
    burst_stop(s);
    s->active = true;
}
static inline void burst_arm_output(iec_burst_shift *s, uint8_t byte, uint8_t t2l) {
    burst_stop(s);
    s->active = s->output = true;
    s->byte = byte;
    s->half_period = (unsigned)t2l + 2;
    s->until_edge = s->half_period;
}
static inline void burst_sample(iec_burst_shift *s, bool rising, bool data) {
    if (s->active && !s->output && rising) {
        s->byte = (uint8_t)((s->byte << 1) | data);
        if (++s->bits == 8) {
            s->complete = true;
            s->active = false;
        }
    }
}
// One PHI2 cycle; retain the final DATA bit for a further half period.
// Caller must propagate each changed level before advancing another cycle.
static inline bool burst_tick(iec_burst_shift *s) {
    if (!s->active || !s->output || --s->until_edge) return false;
    s->until_edge = s->half_period;
    if (s->complete) {
        s->active = false;
        s->data = true;
    } else if (s->clock) {
        s->data = (s->byte & (0x80u >> s->bits)) != 0;
        s->clock = false;
    } else {
        s->clock = true;
        if (++s->bits == 8) s->complete = true;
    }
    return true;
}
#endif
