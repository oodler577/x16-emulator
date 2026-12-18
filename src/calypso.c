// Calypso network peripheral. BSD-2-Clause, see LICENSE.
#include "calypso.h"
#include "net_socket.h"
#include <stddef.h>
#include <stdio.h>
#include <string.h>

// Wire references: smrobtzz/x16-esp-fw release 9, x16/common/spi.asm,
// x16/net/net.asm, and main/spi.c. Lengths on the wire are little-endian.
enum {
    SLOT_COUNT = 4, BUFFER_SIZE = 16384, SPI_HEADER = 3, REQUEST_HEADER = 4, REQUEST_COMMAND = 2,
    READ_BUFFER = 2, WRITE_DMA = 3, READ_DMA = 4, WRITE_DONE = 7, READ_DONE = 8,
    READY_REQUEST = 1, READY_RESPONSE = 2,
    OPEN = 10, CLOSE = 11, SEND = 12, RECEIVE = 13, RESOLVE = 14,
    // Status: release 9.3 and later set bit 2 with every error; its code is in bits 5-7.
    HAS_DATA = 1, CONNECTED = 2, FAULT = 4, REFUSED = FAULT | (1 << 5), FAILED = FAULT | (7 << 5)
};

bool calypso_enabled;
static net_socket *slots[SLOT_COUNT], *resolver;
static uint8_t request[8 + BUFFER_SIZE], response[4 + BUFFER_SIZE];
static size_t request_size, response_size, position;
static uint8_t command, address, ready;
static uint8_t errors[SLOT_COUNT]; // kept after a close, until the slot's next open
static bool resolving;

void calypso_close(void)
{
    calypso_enabled = false;
    for (unsigned i = 0; i < SLOT_COUNT; ++i) {
        net_socket_destroy(slots[i]);
        slots[i] = NULL;
    }
    net_socket_destroy(resolver);
    resolver = NULL;
}

void calypso_reset(void)
{
    if (!calypso_enabled) return;
    for (unsigned i = 0; i < SLOT_COUNT; ++i) net_socket_disconnect(slots[i]);
    net_socket_disconnect(resolver);
    ready = READY_REQUEST;
    resolving = false;
    request_size = response_size = position = 0;
    memset(errors, 0, sizeof(errors));
}

bool calypso_enable(void)
{
    for (unsigned i = 0; i < SLOT_COUNT; ++i) {
        slots[i] = net_socket_create();
        if (!slots[i]) goto fail;
    }
    resolver = net_socket_create();
    if (!resolver) goto fail;
    calypso_enabled = true;
    calypso_reset();
    return true;

fail:
    calypso_close();
    return false;
}

static uint8_t slot_error(unsigned slot)
{
    if (net_socket_state(slots[slot]) != NET_FAILED) return errors[slot];
    return net_socket_refused(slots[slot]) ? REFUSED : FAILED;
}

static void resolve_response(void)
{
    int state = net_socket_state(resolver);
    if (state == NET_DIALING) return;

    memset(response, 0, 19);
    response[0] = 18;
    response[18] = 1;
    if (state == NET_CLOSED && net_socket_available(resolver) == 4) {
        for (unsigned i = 1; i <= 4; ++i) response[i] = net_socket_read(resolver);
        response[17] = 4;
        response[18] = 0;
    }
    response_size = 19;
    resolving = false;
    ready = READY_RESPONSE;
}

static void handle_request(void)
{
    response[0] = 1;
    response[1] = 1;
    response_size = 2;
    ready = READY_RESPONSE;
    if (request_size <= REQUEST_HEADER) return;

    const uint8_t *args = request + REQUEST_HEADER;
    size_t length = request_size - REQUEST_HEADER;
    size_t count = length >= 3 ? args[1] | (size_t)args[2] << 8 : 0;
    if (count > BUFFER_SIZE) count = BUFFER_SIZE;

    switch (request[REQUEST_COMMAND]) {
        case OPEN:
            if (length >= 21 && args[16] == 4 && args[17] < SLOT_COUNT && args[18] == 1) {
                char ip[16], port[6];
                snprintf(ip, sizeof(ip), "%u.%u.%u.%u",
                         args[0], args[1], args[2], args[3]);
                snprintf(port, sizeof(port), "%u", args[19] | (unsigned)args[20] << 8);
                errors[args[17]] = 0;
                response[1] = !net_socket_connect(slots[args[17]], ip, port);
            }
            break;
        case CLOSE:
            if (args[0] < SLOT_COUNT) {
                errors[args[0]] = slot_error(args[0]);
                net_socket_disconnect(slots[args[0]]);
                response[1] = 0;
            }
            break;
        case SEND:
        case RECEIVE: {
            bool send = request[REQUEST_COMMAND] == SEND;
            size_t transferred = 0;
            response[0] = 3;
            response_size = 4;
            if (length >= 3 && args[0] < SLOT_COUNT && (!send || (length >= 4 && count <= length - 4))) {
                net_socket *socket = slots[args[0]];
                response[1] = 0;
                while (transferred < count) {
                    if (send) {
                        if (!net_socket_write(socket, args[4 + transferred])) break;
                    } else {
                        int byte = net_socket_read(socket);
                        if (byte < 0) break;
                        response[4 + transferred] = byte;
                    }
                    ++transferred;
                }
                if (!send) response_size += transferred;
            }
            response[2] = transferred & 0xff;
            response[3] = transferred >> 8;
            break;
        }
        case RESOLVE:
            if (args[0] && args[0] <= length - 1) {
                char host[256];
                memcpy(host, args + 1, args[0]);
                host[args[0]] = 0;
                resolving = net_socket_open(resolver, host, "", NET_RESOLVE_IPV4, NULL, NULL);
                if (resolving) ready = 0;
            }
            if (!resolving) {
                memset(response + 1, 0, 18);
                response[0] = 18;
                response[18] = 1;
                response_size = 19;
            }
            break;
    }
}

static uint8_t read_shared(size_t offset)
{
    if (offset == 0) {
        if (resolving) resolve_response();
        return ready;
    }
    if (offset == 9) return 0x42;
    if (offset >= 10 && offset < 10 + SLOT_COUNT) {
        net_socket *socket = slots[offset - 10];
        uint8_t status = net_socket_available(socket) ? HAS_DATA : 0;
        if (net_socket_state(socket) == NET_CONNECTED) status |= CONNECTED;
        return status | slot_error(offset - 10);
    }
    return 0;
}

void calypso_deselect(void)
{
    if (position > SPI_HEADER) {
        if (command == WRITE_DONE && ready == READY_REQUEST && request_size) handle_request();
        if (command == READ_DONE && ready == READY_RESPONSE) {
            ready = READY_REQUEST;
            request_size = response_size = 0;
        }
    }
    position = 0;
}

uint8_t calypso_transfer(uint8_t value)
{
    if (position == 0) {
        command = value;
        if (command == WRITE_DMA && ready == READY_REQUEST) request_size = 0;
    } else if (position == 1) {
        address = value;
    } else if (position >= SPI_HEADER) {
        size_t offset = position - SPI_HEADER;
        if (position < SPI_HEADER + sizeof(request)) ++position;
        if (command == READ_BUFFER) return read_shared(address + offset);
        if (command == READ_DMA && ready == READY_RESPONSE && offset < response_size)
            return response[offset];
        if (command == WRITE_DMA && ready == READY_REQUEST && request_size < sizeof(request))
            request[request_size++] = value;
        return 0xff;
    }
    ++position;
    return 0xff;
}
