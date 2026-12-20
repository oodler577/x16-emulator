// SPDX-License-Identifier: BSD-2-Clause
// Exercise the actual electrical resolver and VIA1 shifter; neither a
// firmware endpoint emulator nor a claim about physical X16 wiring.
#include "iec_bus.h"
#include "via.h"
#include "serial.h"
#include "i2c.h"
#include "joystick.h"
#include <stdio.h>

serial_port_t serial_port;
i2c_port_t i2c_port;
uint8_t Joystick_data;
void i2c_step(void) {}
void joystick_set_latch(bool value) { (void)value; }
void joystick_set_clock(bool value) { (void)value; }
bool serial_port_read_clk(void) { return serial_port.in.clk && serial_port.out.clk; }
bool serial_port_read_data(void) { return serial_port.in.data && serial_port.out.data; }
void meatloaf_reset(void) {}
void meatloaf_tick(void) {}
bool meatloaf_close(void) { return true; }
void iec_drive_tick(void) {}
void iec_drive_reset(void) {}
bool iec_drive_close(void) { return true; }
void iec_firmware_probe_reset(void) {}
void iec_firmware_probe_step(unsigned clocks, unsigned mhz) { (void)clocks; (void)mhz; }
void iec_firmware_probe_before_read(void) {}
#define CHECK(x) do { if (!(x)) { fprintf(stderr,"line %d: %s\n",__LINE__,#x); return 1; } } while(0)

int main(void) {
    via1_init();
    iec_burst_enabled = iec_srq_enabled = true;
    CHECK(iec_bus_register(IEC_BUS_FIRMWARE_PROBE));
    iec_reset();
    via1_write(14,0x84); // enable SR IRQ
    for (unsigned mhz=2; mhz<=8; mhz+=6) {
        unsigned half = 5*mhz; // exact physical 5us half-clock
        via1_write(11,5<<2);
        via1_write(8,half-2);
        for (unsigned byte=0;byte<256;++byte) {
            via1_write(10,byte);
            CHECK(!(via1_read(13,false)&4));
            CHECK(iec_bus_read_srq() && serial_port_read_data());
            unsigned falling=0,rising=0,received=0;
            bool old=true;
            for (unsigned c=1;c<=17*half;++c) {
                via1_step(1);
                bool now = iec_bus_read_srq();
                if(now != old) {
                    CHECK(c % half == 0);
                    if(now) {
                        ++rising;
                        received=(received<<1)|serial_port_read_data();
                    } else ++falling;
                }
                CHECK(!!(via1_read(13,false)&4) == (rising==8));
                old=now;
            }
            CHECK(falling==8 && rising==8 && received==byte);
            CHECK(!via1_burst_clocking() && serial_port_read_data());
            CHECK(via1_irq());
        }
        via1_write(11,3<<2);
        for (unsigned byte=0;byte<256;++byte) {
            via1_write(10,0); // arm
            for (unsigned bit=0;bit<8;++bit) {
                bool data=(byte&(0x80>>bit))!=0;
                iec_bus_srq_sample(IEC_BUS_FIRMWARE_PROBE,false,!data);
                iec_bus_srq_sample(IEC_BUS_FIRMWARE_PROBE,true,data);
                CHECK(!!(via1_read(13,true)&4)==(bit==7));
            }
            CHECK(via1_read(10,true)==byte && via1_irq());
            // No ninth bit after completion; a debug read must not rearm.
            iec_bus_srq_sample(IEC_BUS_FIRMWARE_PROBE,false,false);
            iec_bus_srq_sample(IEC_BUS_FIRMWARE_PROBE,true,true);
            CHECK(via1_read(10,false)==byte);
            CHECK(!(via1_read(13,false)&4));
        }
    }
    // Open collector resolution: external device can hold DATA low.
    via1_write(11,5<<2);
    via1_write(8,8);
    via1_write(10,0xff);
    iec_bus_lines(IEC_BUS_FIRMWARE_PROBE,true,false);
    for (unsigned i=0;i<20;++i) via1_step(1);
    CHECK(!serial_port_read_data());
    via1_write(11,0); // abort releases master clock/data
    CHECK(iec_bus_host_srq() && iec_bus_host_data());
    iec_bus_lines(IEC_BUS_FIRMWARE_PROBE,true,true);
    CHECK(serial_port_read_data());
    // Legacy mode remains CB1 notification rather than an SR completion.
    via1_write(12,0x10);
    via1_write(13,0x7f);
    iec_bus_srq(IEC_BUS_FIRMWARE_PROBE,false);
    iec_bus_srq(IEC_BUS_FIRMWARE_PROBE,true);
    CHECK((via1_read(13,false)&0x14)==0x10);
    puts("VIA1 burst shift modes 3/5: all 256 bytes, 2 and 8 MHz, MSB first, eight edges, IRQ, open drain, abort and native CB1 notification: PASS");
    return 0;
}
