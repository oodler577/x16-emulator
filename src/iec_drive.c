// SPDX-License-Identifier: BSD-2-Clause
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <inttypes.h>

#define CHIPS_IMPL
#include "extern/chips/m6502.h"
#include "extern/chips/m6522.h"
#include "iec_drive.h"
#include "serial.h"

enum { TRACKS = 40, TRACK_BYTES = 7692, SECTOR_BYTES = 256 };
static const uint8_t gcr[16] = {
    10, 11, 18, 19, 14, 15, 22, 23, 9, 25, 26, 27, 13, 29, 30, 21
};
static const unsigned zone_bytes[] = {6250, 6666, 7142, 7692};

static struct {
    m6502_t cpu;
    m6522_t bus_via, disk_via;
    uint64_t pins;
    uint8_t rom[0x4000], ram[0x800];
    uint8_t track[TRACKS][TRACK_BYTES];
    unsigned tracks, halftrack, position, phase, bit_clock;
    unsigned bit_count, shift, cycle_credit, unit;
    unsigned write_count;
    uint8_t write_byte;
    uint8_t disk_byte;
    bool sync, byte_ready;
} drive;

bool iec_enabled;
static uint8_t *disk_image;
static size_t disk_size;
static const char *writeback_path;
static bool dirty_track[TRACKS];
static FILE *trace;
static uint64_t trace_cycles;
static unsigned last_lines;

static unsigned
zone(unsigned track)
{
    return track <= 17 ? 3 : track <= 24 ? 2 : track <= 30 ? 1 : 0;
}

static unsigned
sectors(unsigned track)
{
    static const unsigned count[] = {17, 18, 19, 21};
    return count[zone(track)];
}

static unsigned
sector_offset(unsigned track, unsigned sector)
{
    for (unsigned t = 1; t < track; t++) sector += sectors(t);
    return sector * SECTOR_BYTES;
}

static void
encode(const uint8_t *data, unsigned size, uint8_t *out)
{
    for (unsigned i = 0; i < size; i += 4) {
        uint64_t bits = 0;
        for (unsigned j = 0; j < 4; j++) {
            bits = (bits << 10) | (gcr[data[i+j] >> 4] << 5) | gcr[data[i+j] & 15];
        }
        for (unsigned j = 0; j < 5; j++) *out++ = (uint8_t)(bits >> (32 - j*8));
    }
}

static bool
read_d64(const char *path)
{
    const size_t limit = 197376;
    uint8_t *image = malloc(limit + 1);
    if (!image) return false;
    FILE *file = fopen(path, "rb");
    size_t size = file ? fread(image, 1, limit + 1, file) : 0;
    bool read_ok = file && !ferror(file);
    if (file) fclose(file);
    // Support standard and 40-track sector images. Error-information tables
    // need separate translation into physical fault patterns.
    if (!read_ok || (size != 174848 && size != 196608)) {
        fprintf(stderr, "IEC: expected a 35- or 40-track D64 without an error table: %s\n", path);
        free(image);
        return false;
    }
    drive.tracks = size == 174848 ? 35 : 40;
    const uint8_t *bam = image + sector_offset(18, 0);
    for (unsigned t = 1; t <= drive.tracks; t++) {
        uint8_t *out = drive.track[t-1];
        memset(out, 0x55, TRACK_BYTES);
        for (unsigned s = 0; s < sectors(t); s++) {
            uint8_t header[] = {8, (uint8_t)(s ^ t ^ bam[162] ^ bam[163]),
                                (uint8_t)s, (uint8_t)t, bam[163], bam[162], 15, 15};
            uint8_t data[260] = {7};
            memcpy(data + 1, image + sector_offset(t, s), SECTOR_BYTES);
            for (unsigned i = 1; i <= SECTOR_BYTES; i++) data[257] ^= data[i];
            memset(out, 0xff, 5);
            encode(header, sizeof header, out + 5);
            memset(out + 24, 0xff, 5);
            encode(data, sizeof data, out + 29);
            out += 362;
        }
    }
    disk_image = image;
    disk_size = size;
    return true;
}

bool
iec_attach(const char *model, unsigned unit, const char *rom, const char *image)
{
    if (iec_enabled || (strcmp(model, "1541") && strcmp(model, "1541-II")) ||
        unit < 8 || unit > 11) {
        fprintf(stderr, "IEC: specify one 1541 or 1541-II on device 8 through 11\n");
        return false;
    }
    FILE *file = fopen(rom, "rb");
    bool valid = file && fread(drive.rom, 1, sizeof drive.rom, file) == sizeof drive.rom &&
                 fgetc(file) == EOF && !ferror(file);
    if (file) fclose(file);
    if (!valid) {
        fprintf(stderr, "IEC: expected a readable 16 KiB drive ROM: %s\n", rom);
        return false;
    }
    if (!read_d64(image)) return false;
    drive.unit = unit;
    drive.halftrack = 36;
    iec_enabled = true;
    return true;
}

bool
iec_open_trace(const char *path)
{
    trace = fopen(path, "wx");
    if (!trace) {
        perror(path);
        return false;
    }
    setvbuf(trace, NULL, _IOLBF, 0);
    last_lines = 0xff;
    fputs("x16_cycles,atn,clk,data,reset,srq\n", trace);
    return true;
}

void
iec_reset(void)
{
    if (!iec_enabled) return;
    if (trace) fprintf(trace, "%" PRIu64 ",1,1,1,0,1\n", trace_cycles);
    last_lines = 0xff;
    drive.pins = m6502_init(&drive.cpu, &(m6502_desc_t){0});
    m6522_init(&drive.bus_via);
    m6522_init(&drive.disk_via);
    drive.bit_count = drive.shift = drive.bit_clock = drive.cycle_credit = 0;
    drive.sync = drive.byte_ready = false;
    drive.write_count = 0;
    serial_port.in.atn = 0;
    serial_port.in.clk = serial_port.in.data = 1;
    serial_port.out.clk = serial_port.out.data = 1;
}

static void
disk_tick(void)
{
    m6522_t *via = &drive.disk_via;
    uint8_t outputs = via->pb.outr & via->pb.ddr;
    unsigned phase = outputs & 3;
    if ((via->pb.ddr & 3) == 3) {
        if (phase == ((drive.phase + 1) & 3) && drive.halftrack < TRACKS*2)
            drive.halftrack++;
        else if (phase == ((drive.phase + 3) & 3) && drive.halftrack > 2)
            drive.halftrack--;
    }
    drive.phase = phase;
    drive.byte_ready = false;
    if (!(outputs & 4)) return;

    // The 1541 density selector chooses 4.00, 3.75, 3.50 or 3.25 us/bit.
    unsigned period = 16 - ((outputs >> 5) & 3);
    drive.bit_clock += 4;
    if (drive.bit_clock < period) return;
    drive.bit_clock -= period;

    unsigned track = drive.halftrack / 2;
    unsigned length = zone_bytes[zone(track)] * 8;
    if (drive.position >= length) drive.position %= length;
    bool writing = writeback_path && M6522_PCR_CB2_OUTPUT(via) && !via->pb.c2_out;
    if (writing) {
        if (!drive.write_count) drive.write_byte = via->pa.outr;
        if (track <= drive.tracks && !(drive.halftrack & 1)) {
            uint8_t *cell = &drive.track[track-1][drive.position/8];
            unsigned mask = 0x80 >> (drive.position%8);
            *cell = (*cell & ~mask) | ((drive.write_byte & (0x80 >> drive.write_count)) ? mask : 0);
            dirty_track[track-1] = true;
        }
        bool byte_done = ++drive.write_count == 8;
        if (byte_done) drive.write_count = 0;
        drive.sync = false;
        drive.shift = drive.bit_count = 0;
        if (byte_done && via->pa.c2_out) {
            drive.byte_ready = true;
            m6502_set_p(&drive.cpu, m6502_p(&drive.cpu) | M6502_VF);
        }
        if (++drive.position == length) drive.position = 0;
        return;
    }
    drive.write_count = 0;
    unsigned bit = 0;
    if (track <= drive.tracks && !(drive.halftrack & 1))
        bit = (drive.track[track-1][drive.position/8] >> (7 - drive.position%8)) & 1;
    if (++drive.position == length) drive.position = 0;

    drive.shift = ((drive.shift << 1) | bit) & 0x3ff;
    drive.sync = drive.shift == 0x3ff;
    if (drive.sync) {
        drive.bit_count = 0;
    } else if (++drive.bit_count == 8) {
        drive.bit_count = 0;
        drive.disk_byte = (uint8_t)drive.shift;
        if (via->pa.c2_out) {
            drive.byte_ready = true;
            m6502_set_p(&drive.cpu, m6502_p(&drive.cpu) | M6502_VF);
        }
    }
}

static void
drive_tick(void)
{
    disk_tick();
    uint64_t pins = m6502_tick(&drive.cpu, drive.pins);
    unsigned addr = M6502_GET_ADDR(pins);
    unsigned select = addr & 0x9c00;
    uint64_t bus = pins & (M6522_RS_PINS | M6522_RW | 0xff0000ULL);
    uint64_t serial = bus;
    uint64_t disk = bus;
    if (select == 0x1800) serial |= M6522_CS1;
    if (select == 0x1c00) disk |= M6522_CS1;

    bool atn = serial_port.in.atn;
    uint8_t serial_inputs = 0x1a | ((drive.unit - 8) << 5);
    if (atn) serial_inputs |= 0x80;
    if (!serial_port_read_clk()) serial_inputs |= 0x04;
    if (!serial_port_read_data()) serial_inputs |= 0x01;
    M6522_SET_PAB(serial, 0xff, serial_inputs);
    if (atn) serial |= M6522_CA1;
    uint8_t disk_inputs = (drive.sync ? 0x6f : 0xef) | (writeback_path ? 0x10 : 0);
    M6522_SET_PAB(disk, drive.disk_byte, disk_inputs);
    if (!drive.byte_ready) disk |= M6522_CA1;

    serial = m6522_tick(&drive.bus_via, serial);
    disk = m6522_tick(&drive.disk_via, disk);
    if (pins & M6502_RW) {
        uint8_t value = 0xff;
        if (addr >= 0xc000) value = drive.rom[addr - 0xc000];
        else if (select == 0x1800) value = M6522_GET_DATA(serial);
        else if (select == 0x1c00) value = M6522_GET_DATA(disk);
        else if (!(addr & 0x9800)) value = drive.ram[addr & 0x7ff];
        M6502_SET_DATA(pins, value);
    } else if (!(addr & 0x9800)) {
        drive.ram[addr & 0x7ff] = M6502_GET_DATA(pins);
    }

    uint8_t outputs = drive.bus_via.pb.outr & drive.bus_via.pb.ddr;
    serial_port.out.clk = !(outputs & 0x08);
    serial_port.out.data = !(outputs & 0x02) && (!!(outputs & 0x10) == atn);
    drive.pins = pins & ~M6502_IRQ;
    if ((serial | disk) & M6522_IRQ) drive.pins |= M6502_IRQ;
}

static void
trace_bus(uint64_t timestamp)
{
    if (!trace) return;
    unsigned lines = (!serial_port.in.atn << 2) |
                     (serial_port_read_clk() << 1) | serial_port_read_data();
    if (lines == last_lines) return;
    last_lines = lines;
    fprintf(trace, "%" PRIu64 ",%u,%u,%u,1,1\n", timestamp,
            (lines >> 2) & 1, (lines >> 1) & 1, lines & 1);
}

void
iec_step(unsigned clocks, unsigned host_mhz)
{
    trace_bus(trace_cycles);
    drive.cycle_credit += clocks;
    while (drive.cycle_credit >= host_mhz) {
        drive.cycle_credit -= host_mhz;
        drive_tick();
        trace_bus(trace_cycles + clocks - drive.cycle_credit);
    }
    trace_cycles += clocks;
}

void
iec_set_writeback(const char *path)
{
    writeback_path = path;
}

static unsigned
read_track_bit(const uint8_t *track, unsigned length, unsigned position)
{
    position %= length;
    return (track[position / 8] >> (7 - position % 8)) & 1;
}

static bool
decode(const uint8_t *track, unsigned length, unsigned position,
       uint8_t *bytes, unsigned count)
{
    for (unsigned byte = 0; byte < count; byte++) {
        unsigned result = 0;
        for (unsigned nibble = 0; nibble < 2; nibble++) {
            unsigned code = 0;
            for (unsigned bit = 0; bit < 5; bit++)
                code = (code << 1) | read_track_bit(track, length, position++);
            unsigned value = 0;
            while (value < 16 && gcr[value] != code) value++;
            if (value == 16) return false;
            result = (result << 4) | value;
        }
        bytes[byte] = result;
    }
    return true;
}

static void
collect_sectors(unsigned number)
{
    if (!dirty_track[number-1]) return;
    const uint8_t *track = drive.track[number-1];
    unsigned length = zone_bytes[zone(number)] * 8;
    unsigned ones = 0;
    int sector = -1;
    // Scan through the first wrap to also read a block that spans the splice.
    for (unsigned pos = 0; pos < length + 4000; pos++) {
        if (read_track_bit(track, length, pos)) {
            ones++;
            continue;
        }
        bool after_sync = ones >= 10;
        ones = 0;
        if (!after_sync) continue;
        uint8_t header[8];
        if (decode(track, length, pos, header, 1) && header[0] == 8) {
            sector = -1;
            if (decode(track, length, pos, header, sizeof header) &&
                header[3] == number && header[2] < sectors(number) &&
                header[1] == (header[2] ^ header[3] ^ header[4] ^ header[5])) {
                sector = header[2];
            }
        } else if (sector >= 0) {
            uint8_t block[258];
            if (decode(track, length, pos, block, sizeof block) && block[0] == 7) {
                uint8_t check = 0;
                for (unsigned i = 1; i <= SECTOR_BYTES; i++) check ^= block[i];
                if (check == block[257]) {
                    memcpy(disk_image + sector_offset(number, (unsigned)sector),
                           block + 1, SECTOR_BYTES);
                    sector = -1;
                }
            }
        }
    }
}

bool
iec_close(void)
{
    if (trace) {
        fclose(trace);
        trace = NULL;
    }
    bool saved = true;
    if (writeback_path) {
        for (unsigned track = 1; track <= drive.tracks; track++) collect_sectors(track);
        FILE *out = fopen(writeback_path, "wbx");
        saved = out && fwrite(disk_image, 1, disk_size, out) == disk_size;
        if (out) {
            if (fclose(out) != 0) saved = false;
            if (!saved) remove(writeback_path);
        }
        if (!saved) fprintf(stderr, "IEC: could not save D64 copy: %s\n", writeback_path);
        else fprintf(stderr, "IEC: saved D64 copy: %s\n", writeback_path);
        writeback_path = NULL;
    }
    free(disk_image);
    disk_image = NULL;
    return saved;
}
