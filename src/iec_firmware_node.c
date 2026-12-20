// SPDX-License-Identifier: BSD-2-Clause
// Research-only single-use Node-API module. No host sockets in the CPU path.
// JS callback runs the other local virtual machine synchronously.
#include <node_api.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include "iec_firmware_probe.h"
#include "memory.h"

static napi_env runtime;
static napi_ref exchange_ref;
static bool started, closed, complete, marker_only, interactive;
static char marker[128];
static size_t marker_pos, ready_pos;
static char **saved_args;
static uint32_t saved_argc;
static const char ready[] = "READY.";
static uint8_t *fixture;
static size_t fixture_len, fixture_ready_pos;

static void show_exception(void) {
    napi_value err, str;
    char text[512];
    bool pending = false;
    if (napi_is_exception_pending(runtime, &pending) == napi_ok && pending &&
        napi_get_and_clear_last_exception(runtime, &err) == napi_ok &&
        napi_coerce_to_string(runtime, err, &str) == napi_ok &&
        napi_get_value_string_utf8(runtime, str, text, sizeof text, NULL) == napi_ok)
        fprintf(stderr, "Firmware callback: %s\n", text);
}
static bool direct_exchange(uint64_t ns, unsigned outputs, unsigned *inputs) {
    napi_handle_scope scope;
    napi_value args[2], result, callback, global;
    uint32_t value;
    if (napi_open_handle_scope(runtime, &scope) != napi_ok) return false;
    bool ok = napi_get_reference_value(runtime, exchange_ref, &callback) == napi_ok &&
        napi_get_global(runtime, &global) == napi_ok &&
        napi_create_double(runtime, (double)ns, &args[0]) == napi_ok &&
        napi_create_uint32(runtime, outputs, &args[1]) == napi_ok &&
        napi_call_function(runtime, global, callback, 2, args, &result) == napi_ok &&
        napi_get_value_uint32(runtime, result, &value) == napi_ok;
    if (ok) *inputs = value;
    else show_exception();
    napi_close_handle_scope(runtime, scope);
    return ok;
}

bool iec_firmware_node_echo(uint8_t c) {
    if (interactive) return false;
    // Install the pinned diagnostic PRG once BASIC initialization is complete.
    // This deliberately bypasses only its LOAD, not any of its network calls.
    if (fixture) {
        if (c == (uint8_t)ready[fixture_ready_pos]) {
            if (!ready[++fixture_ready_pos]) {
                for (size_t i=2; i<fixture_len; ++i)
                    write6502((uint16_t)(0x0801+i-2), 0, fixture[i]);
                free(fixture); fixture = NULL;
            }
        } else fixture_ready_pos = c == (uint8_t)ready[0] ? 1 : 0;
    }
    // The supervisor still verifies the complete guest transcript. This
    // merely stops the VM after the same marker then READY as the pipe probe.
    if (!complete) {
        if (marker_only && !fixture) {
            // A return to BASIC before the terminal greeting is a failed
            // fixture. Let the Python transcript verifier report the failure.
            if (c == (uint8_t)ready[ready_pos]) {
                if (!ready[++ready_pos]) return true;
            } else ready_pos = c == (uint8_t)ready[0] ? 1 : 0;
        }
        if (c == (uint8_t)marker[marker_pos]) {
            if (!marker[++marker_pos]) { complete = true; if (marker_only) return true; }
        } else marker_pos = c == (uint8_t)marker[0] ? 1 : 0;
    } else {
        if (c == (uint8_t)ready[ready_pos]) {
            if (!ready[++ready_pos]) return true;
        } else ready_pos = c == (uint8_t)ready[0] ? 1 : 0;
    }
    return false;
}

static napi_value problem(napi_env env, const char *s) {
    napi_throw_error(env, NULL, s);
    return NULL;
}
static napi_value start(napi_env env, napi_callback_info info) {
    napi_value a[5], result;
    size_t n = 5, len;
    void *fixture_data;
    bool arr;
    napi_valuetype type;
    uint32_t count;
    if (started || closed) return problem(env, "Research process is single use");
    if (napi_get_cb_info(env, info, &n, a, NULL, NULL) != napi_ok || n != 5 ||
        napi_get_buffer_info(env, a[4], &fixture_data, &fixture_len) != napi_ok ||
        napi_get_value_bool(env, a[3], &marker_only) != napi_ok ||
        napi_is_array(env, a[0], &arr) != napi_ok || !arr ||
        napi_get_array_length(env, a[0], &count) != napi_ok || !count || count > 64 ||
        napi_typeof(env, a[1], &type) != napi_ok || type != napi_function ||
        napi_get_value_string_utf8(env, a[2], NULL, 0, &len) != napi_ok || len >= sizeof marker ||
        napi_get_value_string_utf8(env, a[2], marker, sizeof marker, NULL) != napi_ok)
        return problem(env, "Expected argv, exchange callback, marker (empty for interactive)");
    interactive = len == 0;
    if (interactive && (marker_only || fixture_len)) return problem(env, "Interactive session cannot use a diagnostic fixture");
    if (fixture_len) {
        const uint8_t *data = fixture_data;
        if (!marker_only || fixture_len > 8192 || fixture_len < 16 || data[0] != 1 || data[1] != 8)
            return problem(env, "Invalid diagnostic PRG fixture");
        fixture = malloc(fixture_len);
        if (!fixture) return problem(env, "Fixture allocation failed");
        memcpy(fixture, data, fixture_len);
    }
    saved_args = calloc(count+1, sizeof *saved_args);
    if (!saved_args) return problem(env, "Allocation failed");
    saved_argc = count;
    for (uint32_t i=0; i<count; ++i) {
        napi_value item;
        if (napi_get_element(env, a[0], i, &item) != napi_ok ||
            napi_get_value_string_utf8(env, item, NULL, 0, &len) != napi_ok || len > 4096)
            return problem(env, "Bad research argument");
        saved_args[i] = malloc(len+1);
        if (!saved_args[i] || napi_get_value_string_utf8(env, item, saved_args[i], len+1, NULL) != napi_ok)
            return problem(env, "Argument allocation failed");
    }
    runtime = env;
    if (napi_create_reference(env, a[1], 1, &exchange_ref) != napi_ok)
        return problem(env, "Cannot retain exchange function");
    iec_firmware_probe_set_callback(direct_exchange);
    started = true;
    int rc = x16_research_main((int)count, saved_args);
    if (rc) return problem(env, "X16 research initialization failed");
    napi_get_undefined(env, &result);
    return result;
}
static napi_value slice(napi_env env, napi_callback_info info) {
    size_t n = 1;
    napi_value a, result;
    uint32_t cycles;
    if (!started || closed || napi_get_cb_info(env, info, &n, &a, NULL, NULL) != napi_ok || n != 1 ||
        napi_get_value_uint32(env, a, &cycles) != napi_ok || !cycles || cycles > 1000000)
        return problem(env, "Bad research slice");
    bool alive = x16_research_slice(cycles);
    napi_get_boolean(env, alive, &result);
    return result;
}
static napi_value finish(napi_env env, napi_callback_info info) {
    (void)info;
    napi_value result;
    if (!started || closed) return problem(env, "Research process not active");
    closed = true;
    int rc = x16_research_close();
    iec_firmware_probe_set_callback(NULL);
    napi_delete_reference(env, exchange_ref);
    for (uint32_t i=0; i<saved_argc; ++i) free(saved_args[i]);
    free(saved_args);
    free(fixture); fixture = NULL;
    napi_create_int32(env, rc, &result);
    return result;
}
// Fixed diagnostic output region, accessible only after this exact fixture
// completion marker. Read actual received bytes in guest unbanked RAM.
static napi_value fast_load_capture(napi_env env, napi_callback_info info) {
    (void)info;
    if (!started || closed || !complete || strcmp(marker,"FAST-LOAD-DONE"))
        return problem(env, "Fast LOAD diagnostic has not completed");
    unsigned len = debug_read6502(0x83f1,0,-1) |
                   ((unsigned)debug_read6502(0x83f2,0,-1) << 8);
    if (len > 4096) return problem(env, "Fast LOAD diagnostic length overflow");
    napi_value result;
    uint8_t *data;
    if (napi_create_buffer(env,len+3,(void **)&data,&result) != napi_ok)
        return problem(env,"Fast LOAD capture allocation failed");
    data[0] = debug_read6502(0x83f0,0,-1);
    data[1] = len & 255; data[2] = len >> 8;
    for (unsigned i=0;i<len;++i) data[3+i] = debug_read6502(0x6000+i,0,-1);
    return result;
}

NAPI_MODULE_INIT() {
    napi_property_descriptor properties[] = {
        {"start", NULL, start, NULL, NULL, NULL, napi_default, NULL},
        {"slice", NULL, slice, NULL, NULL, NULL, napi_default, NULL},
        {"close", NULL, finish, NULL, NULL, NULL, napi_default, NULL},
        {"captureFastLoad", NULL, fast_load_capture, NULL, NULL, NULL, napi_default, NULL},
    };
    if (napi_define_properties(env, exports, sizeof properties/sizeof properties[0], properties) != napi_ok)
        return problem(env, "Cannot register research module");
    return exports;
}
