// SPDX-License-Identifier: BSD-2-Clause
// Exercise the production shared-bus resolver without a proprietary ROM.
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include "iec_bus.h"
#include "iec_drive.h"
#include "serial.h"

serial_port_t serial_port;
static unsigned ticks, resets, closes;
bool serial_port_read_clk(void) { return serial_port.in.clk && serial_port.out.clk; }
bool serial_port_read_data(void) { return serial_port.in.data && serial_port.out.data; }
void meatloaf_reset(void) {}
void meatloaf_tick(void) {}
bool meatloaf_close(void) { return true; }
void iec_drive_tick(void) { ticks++; }
void iec_drive_reset(void) { resets++; }
bool iec_drive_close(void) { closes++; return true; }
#define CHECK(x) do { if (!(x)) { fprintf(stderr, "check failed: %s\n", #x); return 1; } } while (0)

int main(void)
{
    CHECK(!iec_enabled);
    CHECK(!iec_bus_register((iec_endpoint)IEC_BUS_COUNT));
    CHECK(iec_bus_register(IEC_BUS_1541));
    CHECK(iec_bus_register(IEC_BUS_MEATLOAF));
    CHECK(!iec_bus_register(IEC_BUS_1541));
    CHECK(iec_enabled);
    iec_reset();
    CHECK(resets == 1 && serial_port_read_clk() && serial_port_read_data());
    iec_bus_lines(IEC_BUS_1541, false, true);
    CHECK(!serial_port_read_clk() && serial_port_read_data());
    iec_bus_lines(IEC_BUS_MEATLOAF, true, false);
    CHECK(!serial_port_read_clk() && !serial_port_read_data());
    iec_bus_lines(IEC_BUS_1541, true, true);
    CHECK(serial_port_read_clk() && !serial_port_read_data());
    iec_bus_lines(IEC_BUS_1541, true, false);
    iec_bus_lines(IEC_BUS_MEATLOAF, true, true);
    CHECK(!serial_port_read_data());
    iec_bus_lines(IEC_BUS_1541, true, true);
    CHECK(serial_port_read_data());
    serial_port.in.clk = 0;
    CHECK(!serial_port_read_clk());
    iec_bus_lines(IEC_BUS_MEATLOAF, true, true);
    CHECK(!serial_port_read_clk());
    serial_port.in.clk = 1;
    CHECK(serial_port_read_clk());
    iec_step(7, 8);
    CHECK(ticks == 0);
    iec_step(2, 8);
    CHECK(ticks == 1);
    iec_step(15, 8);
    CHECK(ticks == 3);
    iec_bus_lines(IEC_BUS_MEATLOAF, false, false);
    iec_reset();
    CHECK(resets == 2 && serial_port_read_clk() && serial_port_read_data());
    CHECK(iec_close() && closes == 1 && !iec_enabled);
    CHECK(!iec_bus_present(IEC_BUS_MEATLOAF));
    puts("IEC shared open-collector bus: all assertions passed");
    return 0;
}
