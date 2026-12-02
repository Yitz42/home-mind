// See mic_stream.h. Adapted from pebble-home-assistant-ws, MIT License,
// Copyright (c) 2016 Skylar S.
#include "mic_stream.h"

#if defined(HAS_MIC_STREAM)

#include <pebble_process_info.h>
#include <stddef.h>
#include <string.h>

// First firmware with the stream functions (SDK revision 110).
#define MIC_FW_MAJOR 4
#define MIC_FW_MINOR 43

// Slots of mic_stream_to_phone_start/stop in the firmware's export table.
#define MIC_START_INDEX 678
#define MIC_STOP_INDEX 679

typedef struct {
  MicStartedHandler started;
  void (*stopped)(uint32_t reason, void *context);
} FirmwareHandlers;

// The firmware uses short enums: results come back a byte wide.
typedef uint32_t (*MicStartFn)(FirmwareHandlers handlers, void *context);
typedef void (*MicStopFn)(void);

extern const PebbleProcessInfo __pbl_app_info;

static MicStartedHandler s_started;
static MicStoppedHandler s_stopped;

static void *const *prv_table(void) {
  // The header's sym_table_addr field holds an offset; the loader writes the
  // table address at that offset. Read byte-wise through volatile.
  const volatile uint8_t *header = (const volatile uint8_t *)&__pbl_app_info;
  uint32_t offset = 0;
  for (size_t i = 0; i < sizeof(offset); ++i) {
    ((uint8_t *)&offset)[i] = header[offsetof(PebbleProcessInfo, sym_table_addr) + i];
  }
  void *const *table = NULL;
  for (size_t i = 0; i < sizeof(table); ++i) {
    ((uint8_t *)&table)[i] = header[offset + i];
  }
  return table;
}

static void *prv_fn(uint16_t index) {
  void *const *table = prv_table();
  return table ? table[index] : NULL;
}

bool mic_stream_available(void) {
  static int8_t s_ok = -1;
  if (s_ok < 0) {
    WatchInfoVersion v = watch_info_get_firmware_version();
    s_ok = (v.major > MIC_FW_MAJOR || (v.major == MIC_FW_MAJOR && v.minor >= MIC_FW_MINOR)) &&
           prv_fn(MIC_START_INDEX) && prv_fn(MIC_STOP_INDEX);
  }
  return s_ok;
}

static void prv_stopped(uint32_t reason, void *context) {
  MicStoppedHandler stopped = s_stopped;
  s_started = NULL;
  s_stopped = NULL;
  if (stopped) stopped((MicStop)(reason & 0xFF), context);
}

static void prv_started(void *context) {
  if (s_started) s_started(context);
}

MicStart mic_stream_start(MicStartedHandler started, MicStoppedHandler stopped, void *context) {
  if (!mic_stream_available()) return MicStartUnavailable;
  MicStartFn start = (MicStartFn)prv_fn(MIC_START_INDEX);
  s_started = started;
  s_stopped = stopped;
  MicStart result = (MicStart)(start((FirmwareHandlers) {
    .started = prv_started,
    .stopped = prv_stopped,
  }, context) & 0xFF);
  if (result != MicStartOk) {
    s_started = NULL;
    s_stopped = NULL;
  }
  return result;
}

void mic_stream_stop(void) {
  s_started = NULL;
  s_stopped = NULL;
  if (!mic_stream_available()) return;
  MicStopFn stop = (MicStopFn)prv_fn(MIC_STOP_INDEX);
  stop();
}

#endif
