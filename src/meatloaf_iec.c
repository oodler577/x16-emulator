// SPDX-License-Identifier: BSD-2-Clause
#include <stddef.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "serial.h"
#include "iec_bus.h"
#include "meatloaf_device.h"
#include "meatloaf_network.h"

// Standard Commodore serial IEC, timed in 1-us peripheral cycles.
// The host controls ATN. All devices can see attention bytes; only the
// addressed endpoint receives payload bytes or drives the talk clock.
enum state {
    IDLE, IGNORE, RX_ATN_LOW, RX_READY, RX_START, RX_EOI, RX_BIT_HIGH, RX_BIT_LOW, RX_WAIT_WRITE,
    TX_READY, TX_LISTENER, TX_EOI_LOW, TX_EOI_HIGH, TX_START,
    TX_SETUP, TX_HIGH, TX_ACK, TX_EMPTY
};
enum role { NONE, LISTENER, TALKER };
enum operation { DATA, OPEN_NAME, CLOSE_CHANNEL };
static struct {
    unsigned unit, channel;
    enum state state;
    enum role role;
    enum operation operation;
    bool atn, listening_data, last, clk, data, network;
    unsigned timer, bit;
    uint8_t byte;
    char name[1025];
    size_t name_len;
    bool name_overflow;
} m;

bool meatloaf_network_enabled;

static void lines(bool clk, bool data)
{
    m.clk = clk;
    m.data = data;
    iec_bus_lines(IEC_BUS_MEATLOAF, clk, data);
}

static void state(enum state new_state)
{
    m.state = new_state;
    m.timer = 0;
}

static void finish_listen(void)
{
    if (!m.listening_data) return;
    if (m.operation == OPEN_NAME) {
        if (!m.name_overflow) {
            m.name[m.name_len] = 0;
            if(m.network) ml_net_open(m.channel,m.name);
            else meatloaf_open_channel(m.channel, m.name);
        } else {
            // An invalid path is never silently truncated into another file.
            if(m.network) ml_net_open(m.channel,"");
            else meatloaf_open_channel(m.channel, "");
        }
    } else if (m.operation == DATA) {
        if(m.network) ml_net_end_write(m.channel);
        else meatloaf_end_write(m.channel);
    }
    m.listening_data = false;
}

static bool attention_byte(uint8_t value)
{
    if (value == 0x3f || value == 0x5f) {
        m.role = NONE;
        return true;
    }
    if ((value & 0xe0) == 0x20 || (value & 0xe0) == 0x40) {
        m.network=meatloaf_network_enabled&&(value&31)==16;
        if ((value & 31) != m.unit && !m.network) {
            m.role = NONE;
            return false;
        }
        m.role = (value & 0xe0) == 0x20 ? LISTENER : TALKER;
        m.operation = DATA;
        return true;
    }
    if (m.role == NONE) return false;
    m.channel = value & 15;
    switch (value & 0xf0) {
    case 0xf0:
        if (m.role != LISTENER) return false;
        m.operation = OPEN_NAME;
        m.name_len = 0;
        m.name_overflow = false;
        return true;
    case 0xe0:
        if (m.role != LISTENER) return false;
        m.operation = CLOSE_CHANNEL;
        if(m.network) ml_net_close(m.channel);
        else meatloaf_close_channel(m.channel);
        return true;
    case 0x60:
        m.operation = DATA;
        return true;
    default:
        return false;
    }
}

static bool received_byte(uint8_t value)
{
    if (m.atn) return attention_byte(value);
    if (m.role != LISTENER || !m.listening_data) return false;
    if (m.operation == OPEN_NAME) {
        if (m.name_len < sizeof m.name - 1 && value != 0)
            m.name[m.name_len++] = (char)value;
        else
            m.name_overflow = true;
    } else if (m.operation == DATA) {
        if(m.network) return ml_net_write(m.channel,value);
        meatloaf_write_byte(m.channel, value);
    }
    return true;
}

bool meatloaf_attach(unsigned unit, const char *root, const char *url, bool readonly)
{
    if (unit < 8 || unit > 15 || iec_bus_present(IEC_BUS_MEATLOAF)) return false;
    if (!meatloaf_backend_start(root, url, readonly)) return false;
    if (!iec_bus_register(IEC_BUS_MEATLOAF)) {
        meatloaf_backend_shutdown();
        return false;
    }
    m.unit = unit;
    return true;
}

void meatloaf_reset(void)
{
    unsigned unit = m.unit;
    memset(&m, 0, sizeof m);
    m.unit = unit;
    lines(true, true);
    meatloaf_backend_reset();
    if(meatloaf_network_enabled) ml_net_reset();
}

bool meatloaf_close(void)
{
    lines(true, true);
    if(meatloaf_network_enabled) ml_net_shutdown();
    return meatloaf_backend_shutdown();
}

static void begin_receive(void)
{
    m.bit = 0;
    m.byte = 0;
    lines(true, false); // acknowledge attention / wait for talker's ready
    state(RX_READY);
}

void meatloaf_tick(void)
{
    if(meatloaf_network_enabled) ml_net_tick();
    bool atn = serial_port.in.atn != 0;
    if (atn != m.atn) {
        m.atn = atn;
        if (atn) {
            finish_listen();
            lines(true, false);
            state(RX_ATN_LOW);
        } else if (m.role == TALKER && m.state != IGNORE) {
            // Turnaround: TAKE CLK only after TKSA; host holds DATA.
            if(m.network) ml_net_begin_talk(m.channel);
            lines(false, true);
            state(TX_READY);
        } else if (m.role == LISTENER && m.operation != CLOSE_CHANNEL && m.state != IGNORE) {
            m.listening_data = true;
            begin_receive();
        } else {
            lines(true, true);
            state(IDLE);
        }
        return;
    }
    if (m.timer < 10000000) m.timer++;
    bool clk = serial_port_read_clk();
    // For TX ACK we release our DATA first; this then reflects the other devices.
    bool data = serial_port_read_data();
    switch (m.state) {
    case IDLE:
    case IGNORE:
        break;
    case RX_ATN_LOW:
        if (!clk) state(RX_READY);
        break;
    case RX_READY:
        if (clk) {
            lines(true, true);
            m.bit = 0;
            m.byte = 0;
            state(RX_START);
        }
        break;
    case RX_START:
        if (!clk) {
            state(RX_BIT_HIGH);
        } else if (!m.atn && m.timer >= 200) {
            // Talker keeps CLK released for >200 us to mark the final byte.
            lines(true, false);
            state(RX_EOI);
        }
        break;
    case RX_EOI:
        if (m.timer >= 80) {
            lines(true, true);
            state(RX_START);
        }
        break;
    case RX_BIT_HIGH:
        if (clk) {
            if (data) m.byte |= (uint8_t)(1u << m.bit);
            state(RX_BIT_LOW);
        }
        break;
    case RX_BIT_LOW:
        if (!clk) {
            if (++m.bit == 8) {
                if (received_byte(m.byte)) begin_receive();
                else if(!m.atn&&m.network&&m.operation==DATA&&m.role==LISTENER) {
                    lines(true,true); state(RX_WAIT_WRITE);
                } else {
                    lines(true, true);
                    state(IGNORE);
                }
            } else {
                state(RX_BIT_HIGH);
            }
        }
        break;
    case RX_WAIT_WRITE:
        if(ml_net_write(m.channel,m.byte)) begin_receive();
        break;
    case TX_READY: {
        int result = m.network?ml_net_peek(m.channel,&m.byte,&m.last):meatloaf_peek_byte(m.channel, &m.byte, &m.last);
        if (result == 0) break; // worker runs independently, hold CLK until ready
        // Keep CLK asserted long enough for the host's turnaround detection.
        if (m.timer < 80 || !serial_port.in.clk) break;
        lines(true, true);
        state(result > 0 ? TX_LISTENER : TX_EMPTY);
        break;
    }
    case TX_LISTENER:
        if (data) state(m.last ? TX_EOI_LOW : TX_START);
        break;
    case TX_EOI_LOW:
        if (!data) state(TX_EOI_HIGH);
        break;
    case TX_EOI_HIGH:
        if (data) state(TX_START);
        break;
    case TX_START:
        // A short ready interval precedes the first low-going clock.
        if (m.timer >= 40) {
            m.bit = 0;
            lines(false, (m.byte & 1) != 0);
            state(TX_SETUP);
        }
        break;
    case TX_SETUP:
        if (m.timer >= 70) {
            lines(true, (m.byte & (1u << m.bit)) != 0);
            state(TX_HIGH);
        }
        break;
    case TX_HIGH:
        if (m.timer >= 70) {
            if (++m.bit == 8) {
                lines(false, true);
                state(TX_ACK);
            } else {
                lines(false, (m.byte & (1u << m.bit)) != 0);
                state(TX_SETUP);
            }
        }
        break;
    case TX_ACK:
        if (!data) {
            if(m.network) ml_net_consume(m.channel);
            else meatloaf_consume_byte(m.channel);
            if (m.last) {
                lines(true, true);
                state(IDLE);
            } else {
                state(TX_READY);
            }
        }
        break;
    case TX_EMPTY:
        // The host's EOI/read timeout reports an empty or missing file.
        break;
    }
}
