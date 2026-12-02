#pragma once
// Streams the watch microphone to this app's PebbleKit JS (firmware 4.43+).
//
// No SDK with this API has been published, so it is reached through the
// firmware's exported-function table, only after checking the firmware version.
// Adapted from pebble-home-assistant-ws (src/simply/simply_mic_stream.c),
// MIT License, Copyright (c) 2016 Skylar S.

#include <pebble.h>

#if defined(PBL_PLATFORM_EMERY) || defined(PBL_PLATFORM_FLINT) || defined(PBL_PLATFORM_GABBRO)
#define HAS_MIC_STREAM 1
#endif

typedef enum {
  MicStartOk = 0,
  MicStartBusy,
  MicStartNotForeground,
  MicStartInvalidArgs,
  MicStartNoMemory,
  MicStartWatchface,
  MicStartUnavailable,
} MicStart;

typedef enum {
  MicStopStopped = 0,
  MicStopFocusLost,
  MicStopInterrupted,
  MicStopPhone,      // phone refused, ended or never answered
  MicStopError,
} MicStop;

typedef void (*MicStartedHandler)(void *context);
typedef void (*MicStoppedHandler)(MicStop reason, void *context);

#if defined(HAS_MIC_STREAM)
bool mic_stream_available(void);
MicStart mic_stream_start(MicStartedHandler started, MicStoppedHandler stopped, void *context);
void mic_stream_stop(void);  // no stopped callback follows
#else
#define mic_stream_available() (false)
#define mic_stream_start(a, b, c) ((void)(a), (void)(b), (void)(c), MicStartUnavailable)
#define mic_stream_stop() do { } while (0)
#endif
