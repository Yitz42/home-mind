// HA Claude — talk to Home Assistant (Jeeves / Claude agent), Mind Journal, Ideas lists.
//
// Voice input: on a Pebble Time 2 with firmware 4.43+ and a phone app that
// supports it, the microphone is streamed straight to the phone and
// transcribed by Home Assistant's speech-to-text. Everywhere else (or if the
// phone refuses), the system dictation is used instead.
#include <pebble.h>
#include "mic_stream.h"

// Commands sent to the phone (must match src/pkjs/index.js)
#define CMD_ASK          1
#define CMD_LIST         2
#define CMD_RESET        3
#define CMD_NOTE_START   4
#define CMD_NOTE_CHUNK   5
#define CMD_NOTE_SEND    6
#define CMD_STREAM_BEGIN 7
#define CMD_STREAM_END   8
#define CMD_STREAM_CANCEL 9

#define NUM_ITEMS 9
#define TEXT_BUF_SIZE 2048
#define NOTE_BUF_SIZE 1800
#define DICT_BUF_SIZE 1024
#define RESTART_DELAY_MS 400
#define STREAM_ANSWER_TIMEOUT_MS 5000
#define WAVE_BARS 40
#define WAVE_HEIGHT 64

// What a voice turn is for (also sent to the phone as LIST)
typedef enum { KIND_ASK = 0, KIND_IDEA = 1, KIND_NOTE = 2, KIND_JOURNAL = 3 } VoiceKind;

typedef enum { MODE_ASK, MODE_IDEA, MODE_NOTE } DictMode;
typedef enum { SCREEN_INFO, SCREEN_CHAT, SCREEN_NOTE, SCREEN_STREAM } ScreenMode;
typedef enum { LISTEN_IDLE, LISTEN_ASKING, LISTEN_STREAMING } ListenState;

#define TARGET_ASK 0
#define TARGET_JOURNAL 1

static Window *s_menu_window;
static MenuLayer *s_menu_layer;

static Window *s_text_window;
static ScrollLayer *s_scroll_layer;
static TextLayer *s_text_layer;
static Layer *s_wave_layer;
static char s_text_buf[TEXT_BUF_SIZE];

// Mic level history (0-100), newest at s_wave_head - 1
static uint8_t s_wave[WAVE_BARS];
static int s_wave_head;

static DictationSession *s_dictation;
static DictMode s_dict_mode;
static ScreenMode s_screen = SCREEN_INFO;

// Long note / journal via chunked dictation (fallback path)
static char s_note_buf[NOTE_BUF_SIZE];
static int s_note_pieces;
static int32_t s_note_target;

// Microphone streaming
static bool s_phone_can_stream;    // phone app said it supports streams
static bool s_phone_stream_known;  // phone app answered at all
static char s_voice_status[96] = "No voice attempt yet";
static bool s_stream_refused;      // refused or no answer this launch: use dictation
static ListenState s_listen = LISTEN_IDLE;
static VoiceKind s_stream_kind;
static AppTimer *s_listen_timer;
static AppTimer *s_tick_timer;
static int s_listen_seconds;
static AppTimer *s_reply_timer;    // fires if no reply arrives
#define REPLY_TIMEOUT_MS 150000

static const char *MENU_TITLES[NUM_ITEMS] = {
  "Ask Jeeves", "Long note", "Mind Journal", "Quick idea", "Projects", "Book & Framework",
  "Random", "New conversation", "Voice status"
};
static const char *MENU_SUBTITLES[NUM_ITEMS] = {
  "Ask or tell anything", "Talk as long as you want", "Speak a journal entry",
  "Save to your Ideas", "Ideas list", "Ideas list", "Ideas list", "Clear chat context",
  "Mic streaming diagnostics"
};

static void start_dictation(DictMode mode);
static void start_long_note(int32_t target);

// ---------------------------------------------------------------- text screen

static void update_text_layout(void) {
  if (!s_text_layer) return;
  Layer *root = window_get_root_layer(s_text_window);
  GRect bounds = layer_get_bounds(root);
  const int16_t pad = 6;

  layer_set_frame(text_layer_get_layer(s_text_layer),
                  GRect(pad, 2, bounds.size.w - 2 * pad, 4000));
  text_layer_set_text(s_text_layer, s_text_buf);
  GSize size = text_layer_get_content_size(s_text_layer);
  int16_t h = size.h + 24;
  if (h < bounds.size.h) h = bounds.size.h;

  layer_set_frame(text_layer_get_layer(s_text_layer),
                  GRect(pad, 2, bounds.size.w - 2 * pad, h));
  scroll_layer_set_content_size(s_scroll_layer, GSize(bounds.size.w, h));
  scroll_layer_set_content_offset(s_scroll_layer, GPointZero, false);
}

static void show_text(const char *text) {
  strncpy(s_text_buf, text, TEXT_BUF_SIZE - 1);
  s_text_buf[TEXT_BUF_SIZE - 1] = '\0';
  if (!window_stack_contains_window(s_text_window)) {
    window_stack_push(s_text_window, true);
  } else {
    update_text_layout();
  }
}

// ---------------------------------------------------------------- phone comms

static bool send_cmd(int32_t cmd, const char *text, int32_t list) {
  DictionaryIterator *iter;
  if (app_message_outbox_begin(&iter) != APP_MSG_OK) {
    show_text("Phone not ready. Make sure the Pebble app is open and try again.");
    return false;
  }
  dict_write_int32(iter, MESSAGE_KEY_CMD, cmd);
  if (text) dict_write_cstring(iter, MESSAGE_KEY_TEXT, text);
  dict_write_int32(iter, MESSAGE_KEY_LIST, list);
  app_message_outbox_send();
  return true;
}

static void wave_push(uint8_t level) {
  s_wave[s_wave_head] = level > 100 ? 100 : level;
  s_wave_head = (s_wave_head + 1) % WAVE_BARS;
}

static void wave_reset(void) {
  memset(s_wave, 0, sizeof(s_wave));
  s_wave_head = 0;
  if (s_wave_layer) layer_mark_dirty(s_wave_layer);
}

static void reply_timeout(void *ctx) {
  s_reply_timer = NULL;
  if (window_stack_contains_window(s_text_window) &&
      s_screen != SCREEN_NOTE && s_screen != SCREEN_STREAM) {
    show_text("No reply from the phone after 2.5 minutes.\n\nThe Pebble app may have been paused in the background. Open it on your phone and try again.");
  }
}

static void expect_reply(void) {
  if (s_reply_timer) app_timer_cancel(s_reply_timer);
  s_reply_timer = app_timer_register(REPLY_TIMEOUT_MS, reply_timeout, NULL);
}

static void inbox_received(DictionaryIterator *iter, void *ctx) {
  Tuple *ps = dict_find(iter, MESSAGE_KEY_STATUS);
  if (ps && window_stack_contains_window(s_text_window) &&
      s_screen != SCREEN_NOTE && s_screen != SCREEN_STREAM) {
    show_text(ps->value->cstring);   // progress update, no vibration
    expect_reply();                  // still working: restart the timeout
  }

  Tuple *lv = dict_find(iter, MESSAGE_KEY_LEVELS);
  if (lv && s_listen == LISTEN_STREAMING) {
    for (uint16_t i = 0; i < lv->length; i++) wave_push(lv->value->data[i]);
    if (s_wave_layer) layer_mark_dirty(s_wave_layer);
  }

  Tuple *st = dict_find(iter, MESSAGE_KEY_STREAM);
  if (st) {
    s_phone_can_stream = st->value->int32 != 0;
    s_phone_stream_known = true;
  }

  Tuple *t = dict_find(iter, MESSAGE_KEY_TEXT);
  if (!t) return;
  if (s_reply_timer) { app_timer_cancel(s_reply_timer); s_reply_timer = NULL; }
  if (window_stack_contains_window(s_text_window) &&
      s_screen != SCREEN_NOTE && s_screen != SCREEN_STREAM) {
    show_text(t->value->cstring);
    vibes_short_pulse();
  }
}

static void outbox_failed(DictionaryIterator *iter, AppMessageResult reason, void *ctx) {
  if (s_screen != SCREEN_STREAM) {
    show_text("Couldn't reach the phone. Check the Bluetooth connection and try again.");
  }
}

// ---------------------------------------------------------------- streaming

static const char *kind_name(VoiceKind kind) {
  switch (kind) {
    case KIND_IDEA: return "Quick idea";
    case KIND_NOTE: return "Long note";
    case KIND_JOURNAL: return "Mind Journal";
    default: return "Ask Jeeves";
  }
}

// Mirrored bars around a centre line, oldest on the left, newest on the right.
static void wave_update_proc(Layer *layer, GContext *ctx) {
  if (s_listen != LISTEN_STREAMING) return;
  GRect b = layer_get_bounds(layer);
  int16_t mid = b.size.h / 2;
  int16_t slot = b.size.w / WAVE_BARS;
  if (slot < 2) slot = 2;
  int16_t bar_w = slot > 3 ? slot - 2 : slot - 1;
  int16_t x0 = (b.size.w - slot * WAVE_BARS) / 2;
#ifdef PBL_COLOR
  graphics_context_set_fill_color(ctx, GColorCobaltBlue);
#else
  graphics_context_set_fill_color(ctx, GColorBlack);
#endif
  for (int i = 0; i < WAVE_BARS; i++) {
    uint8_t level = s_wave[(s_wave_head + i) % WAVE_BARS];
    int16_t half = (int16_t)(level * (mid - 2) / 100);
    if (half < 1) half = 1;
    graphics_fill_rect(ctx, GRect(x0 + i * slot, mid - half, bar_w, half * 2), 0, GCornerNone);
  }
}

static void cancel_timers(void) {
  if (s_listen_timer) { app_timer_cancel(s_listen_timer); s_listen_timer = NULL; }
  if (s_tick_timer) { app_timer_cancel(s_tick_timer); s_tick_timer = NULL; }
  if (s_wave_layer) layer_mark_dirty(s_wave_layer);  // hides the wave once idle
}

static void show_listening(void) {
  static char buf[160];
  snprintf(buf, sizeof(buf), "%s\n\nListening  %d:%02d\n\nSelect: done\nBack: cancel",
           kind_name(s_stream_kind), s_listen_seconds / 60, s_listen_seconds % 60);
  show_text(buf);
}

static void tick(void *ctx) {
  s_tick_timer = NULL;
  if (s_listen != LISTEN_STREAMING) return;
  s_listen_seconds++;
  show_listening();
  s_tick_timer = app_timer_register(1000, tick, NULL);
}

// Same request through the old dictation path.
static void voice_fallback(VoiceKind kind) {
  switch (kind) {
    case KIND_IDEA: start_dictation(MODE_IDEA); break;
    case KIND_NOTE: start_long_note(TARGET_ASK); break;
    case KIND_JOURNAL: start_long_note(TARGET_JOURNAL); break;
    default: start_dictation(MODE_ASK); break;
  }
}

static void finish_stream(void) {
  bool journal = s_stream_kind == KIND_JOURNAL;
  cancel_timers();
  mic_stream_stop();
  s_listen = LISTEN_IDLE;
  s_screen = journal ? SCREEN_INFO : SCREEN_CHAT;
  vibes_double_pulse();
  show_text(journal ? "Transcribing...\n\nSaving to your journal." : "Transcribing...");
  static char secs[12];
  snprintf(secs, sizeof(secs), "%d", s_listen_seconds);
  if (send_cmd(CMD_STREAM_END, secs, s_stream_kind)) expect_reply();
}

static void cancel_stream(void) {
  cancel_timers();
  mic_stream_stop();
  s_listen = LISTEN_IDLE;
  send_cmd(CMD_STREAM_CANCEL, NULL, s_stream_kind);
}

static void stream_started(void *ctx) {
  if (s_listen != LISTEN_ASKING) return;
  snprintf(s_voice_status, sizeof(s_voice_status), "Streamed OK");
  cancel_timers();
  s_listen = LISTEN_STREAMING;
  s_listen_seconds = 0;
  wave_reset();
  vibes_short_pulse();  // the "talk now" cue
  show_listening();
  s_tick_timer = app_timer_register(1000, tick, NULL);
}

static void stream_stopped(MicStop reason, void *ctx) {
  if (s_listen == LISTEN_ASKING) {
    // Phone refused (Plugins preview off / mic not allowed) or never answered.
    snprintf(s_voice_status, sizeof(s_voice_status),
             "Phone refused the mic (stop reason %d). Check Plugins preview + mic permission.",
             (int)reason);
    cancel_timers();
    s_listen = LISTEN_IDLE;
    s_stream_refused = true;
    voice_fallback(s_stream_kind);
    return;
  }
  if (s_listen == LISTEN_STREAMING) {
    // Interrupted (notification, phone dropped): keep what was recorded.
    s_listen = LISTEN_IDLE;
    cancel_timers();
    bool journal = s_stream_kind == KIND_JOURNAL;
    s_screen = journal ? SCREEN_INFO : SCREEN_CHAT;
    show_text("Mic stopped. Using what was recorded...");
    static char secs2[12];
    snprintf(secs2, sizeof(secs2), "%d", s_listen_seconds);
    if (send_cmd(CMD_STREAM_END, secs2, s_stream_kind)) expect_reply();
  }
}

static void stream_no_answer(void *ctx) {
  s_listen_timer = NULL;
  if (s_listen != LISTEN_ASKING) return;
  snprintf(s_voice_status, sizeof(s_voice_status), "Phone never answered within 5 s");
  mic_stream_stop();
  s_listen = LISTEN_IDLE;
  s_stream_refused = true;
  voice_fallback(s_stream_kind);
}

// Entry point for every voice action.
static void start_voice(VoiceKind kind) {
  if (s_listen != LISTEN_IDLE) return;
  if (!mic_stream_available()) {
    snprintf(s_voice_status, sizeof(s_voice_status), "Watch firmware has no mic stream API");
  } else if (!s_phone_stream_known) {
    snprintf(s_voice_status, sizeof(s_voice_status), "Phone app never reported stream support");
  } else if (!s_phone_can_stream) {
    snprintf(s_voice_status, sizeof(s_voice_status), "Phone app says it can't stream (needs 1.16.0.1+)");
  } else if (s_stream_refused) {
    // keep the earlier reason
  } else {
    if (!send_cmd(CMD_STREAM_BEGIN, NULL, kind)) return;
    MicStart r = mic_stream_start(stream_started, stream_stopped, NULL);
    if (r != MicStartOk) {
      snprintf(s_voice_status, sizeof(s_voice_status), "Mic start failed (code %d)", (int)r);
    }
    if (r == MicStartOk) {
      s_stream_kind = kind;
      s_listen = LISTEN_ASKING;
      s_screen = SCREEN_STREAM;
      static char buf[64];
      snprintf(buf, sizeof(buf), "%s\n\nStarting mic...", kind_name(kind));
      show_text(buf);
      s_listen_timer = app_timer_register(STREAM_ANSWER_TIMEOUT_MS, stream_no_answer, NULL);
      return;
    }
  }
  voice_fallback(kind);
}

// ---------------------------------------------------------------- long note (dictation)

static void note_append(const char *piece) {
  size_t cur = strlen(s_note_buf);
  size_t add = strlen(piece) + (cur ? 1 : 0);
  if (cur + add >= NOTE_BUF_SIZE) {
    size_t drop = cur + add - NOTE_BUF_SIZE + 4;
    if (drop > cur) drop = cur;
    memmove(s_note_buf, s_note_buf + drop, cur - drop + 1);
    if (strlen(s_note_buf) >= 3) memcpy(s_note_buf, "...", 3);
    cur = strlen(s_note_buf);
  }
  if (cur) strncat(s_note_buf, " ", NOTE_BUF_SIZE - cur - 1);
  strncat(s_note_buf, piece, NOTE_BUF_SIZE - strlen(s_note_buf) - 1);
  s_note_pieces++;
}

static void show_note_paused(void) {
  s_screen = SCREEN_NOTE;
  static char buf[TEXT_BUF_SIZE];
  const char *name = s_note_target == TARGET_JOURNAL ? "Journal" : "Long note";
  const char *action = s_note_target == TARGET_JOURNAL ? "SAVE" : "SEND";
  if (s_note_pieces == 0) {
    snprintf(buf, sizeof(buf), "%s (empty)\n\nSelect: start talking\nBack: cancel", name);
  } else {
    snprintf(buf, sizeof(buf),
             "%s paused - %d piece%s\n\nSelect: keep talking\nHold Select: %s\nBack: discard\n\n%s",
             name, s_note_pieces, s_note_pieces == 1 ? "" : "s", action, s_note_buf);
  }
  show_text(buf);
}

static void restart_note_dictation(void *ctx) {
  if (s_screen == SCREEN_NOTE && window_stack_contains_window(s_text_window)) {
    start_dictation(MODE_NOTE);
  }
}

static void start_long_note(int32_t target) {
  s_note_buf[0] = '\0';
  s_note_pieces = 0;
  s_note_target = target;
  s_screen = SCREEN_NOTE;
  if (!send_cmd(CMD_NOTE_START, NULL, target)) return;
  show_text("Listening...");
  start_dictation(MODE_NOTE);
}

static void send_long_note(void) {
  if (s_note_pieces == 0) return;
  if (!send_cmd(CMD_NOTE_SEND, NULL, s_note_target)) return;
  vibes_double_pulse();
  bool journal = s_note_target == TARGET_JOURNAL;
  s_screen = journal ? SCREEN_INFO : SCREEN_CHAT;
  static char buf[TEXT_BUF_SIZE];
  snprintf(buf, sizeof(buf), "%s %d piece%s.\n\n%s",
           journal ? "Saving" : "Sent", s_note_pieces, s_note_pieces == 1 ? "" : "s",
           journal ? "Writing to your journal..." : "Thinking...");
  show_text(buf);
  expect_reply();
}

// ---------------------------------------------------------------- dictation

static void dictation_cb(DictationSession *session, DictationSessionStatus status,
                         char *transcription, void *ctx) {
  bool ok = status == DictationSessionStatusSuccess && transcription && transcription[0];

  if (s_dict_mode == MODE_NOTE) {
    if (ok) {
      send_cmd(CMD_NOTE_CHUNK, transcription, 0);
      note_append(transcription);
      static char buf[TEXT_BUF_SIZE];
      snprintf(buf, sizeof(buf), "Got it (%d)...\n\n%s", s_note_pieces, s_note_buf);
      show_text(buf);
      app_timer_register(RESTART_DELAY_MS, restart_note_dictation, NULL);
    } else {
      show_note_paused();  // never auto-send
    }
    return;
  }

  if (!ok) {
    if (window_stack_contains_window(s_text_window)) {
      show_text("Didn't catch that.\n\nPress Select to try again.");
    }
    return;
  }

  static char msg[DICT_BUF_SIZE + 16];
  if (s_dict_mode == MODE_IDEA) {
    snprintf(msg, sizeof(msg), "idea: %s", transcription);
  } else {
    snprintf(msg, sizeof(msg), "%s", transcription);
  }

  static char waiting[DICT_BUF_SIZE + 32];
  snprintf(waiting, sizeof(waiting), "\"%s\"\n\nThinking...", transcription);
  s_screen = SCREEN_CHAT;
  show_text(waiting);
  if (send_cmd(CMD_ASK, msg, 0)) expect_reply();
}

static void start_dictation(DictMode mode) {
  if (!s_dictation) {
    show_text("Voice isn't available. This watch needs a microphone and the Pebble app connected.");
    return;
  }
  s_dict_mode = mode;
  dictation_session_enable_confirmation(s_dictation, mode == MODE_IDEA);
  dictation_session_start(s_dictation);
}

// ---------------------------------------------------------------- text window

static void text_select_click(ClickRecognizerRef rec, void *ctx) {
  switch (s_screen) {
    case SCREEN_CHAT: start_voice(KIND_ASK); break;
    case SCREEN_NOTE: start_dictation(MODE_NOTE); break;
    case SCREEN_STREAM: if (s_listen == LISTEN_STREAMING) finish_stream(); break;
    default: break;
  }
}

static void text_select_long(ClickRecognizerRef rec, void *ctx) {
  if (s_screen == SCREEN_NOTE) send_long_note();
}

static void text_back_click(ClickRecognizerRef rec, void *ctx) {
  if (s_screen == SCREEN_STREAM && s_listen != LISTEN_IDLE) cancel_stream();
  window_stack_pop(true);
}

static void text_click_config(void *ctx) {
  window_single_click_subscribe(BUTTON_ID_SELECT, text_select_click);
  window_long_click_subscribe(BUTTON_ID_SELECT, 600, text_select_long, NULL);
  window_single_click_subscribe(BUTTON_ID_BACK, text_back_click);
}

static void text_window_load(Window *window) {
  Layer *root = window_get_root_layer(window);
  GRect bounds = layer_get_bounds(root);

  s_scroll_layer = scroll_layer_create(bounds);
  scroll_layer_set_click_config_onto_window(s_scroll_layer, window);
  scroll_layer_set_callbacks(s_scroll_layer, (ScrollLayerCallbacks) {
    .click_config_provider = text_click_config,
  });

  s_text_layer = text_layer_create(GRect(0, 0, bounds.size.w, 4000));
  text_layer_set_font(s_text_layer, fonts_get_system_font(FONT_KEY_GOTHIC_24_BOLD));
  text_layer_set_overflow_mode(s_text_layer, GTextOverflowModeWordWrap);
  text_layer_set_background_color(s_text_layer, GColorClear);
  scroll_layer_add_child(s_scroll_layer, text_layer_get_layer(s_text_layer));
  layer_add_child(root, scroll_layer_get_layer(s_scroll_layer));

  s_wave_layer = layer_create(GRect(0, bounds.size.h - WAVE_HEIGHT - 4, bounds.size.w, WAVE_HEIGHT));
  layer_set_update_proc(s_wave_layer, wave_update_proc);
  layer_add_child(root, s_wave_layer);

  update_text_layout();
}

static void text_window_unload(Window *window) {
  if (s_reply_timer) { app_timer_cancel(s_reply_timer); s_reply_timer = NULL; }
  if (s_listen != LISTEN_IDLE) cancel_stream();
  layer_destroy(s_wave_layer);
  s_wave_layer = NULL;
  text_layer_destroy(s_text_layer);
  s_text_layer = NULL;
  scroll_layer_destroy(s_scroll_layer);
  s_scroll_layer = NULL;
  s_screen = SCREEN_INFO;
}

// ---------------------------------------------------------------- menu

static uint16_t menu_num_rows(MenuLayer *ml, uint16_t section, void *ctx) {
  return NUM_ITEMS;
}

static void menu_draw_row(GContext *gctx, const Layer *cell, MenuIndex *idx, void *ctx) {
  menu_cell_basic_draw(gctx, cell, MENU_TITLES[idx->row], MENU_SUBTITLES[idx->row], NULL);
}

static void menu_select(MenuLayer *ml, MenuIndex *idx, void *ctx) {
  switch (idx->row) {
    case 0: start_voice(KIND_ASK); break;
    case 1: start_voice(KIND_NOTE); break;
    case 2: start_voice(KIND_JOURNAL); break;
    case 3: start_voice(KIND_IDEA); break;
    case 4: case 5: case 6:
      s_screen = SCREEN_INFO;
      show_text("Loading...");
      send_cmd(CMD_LIST, NULL, idx->row - 4);
      break;
    case 7:
      send_cmd(CMD_RESET, NULL, 0);
      s_screen = SCREEN_CHAT;
      show_text("New conversation started.\n\nPress Select to talk.");
      break;
    case 8: {
      static char buf[400];
      WatchInfoVersion v = watch_info_get_firmware_version();
      snprintf(buf, sizeof(buf),
               "Voice status\n\nFirmware: %d.%d.%d\nMic API: %s\nPhone stream: %s\n\nLast: %s",
               v.major, v.minor, v.patch,
               mic_stream_available() ? "yes" : "no",
               !s_phone_stream_known ? "no answer" : (s_phone_can_stream ? "yes" : "no"),
               s_voice_status);
      s_screen = SCREEN_INFO;
      show_text(buf);
      break;
    }
  }
}

static void menu_window_load(Window *window) {
  Layer *root = window_get_root_layer(window);
  s_menu_layer = menu_layer_create(layer_get_bounds(root));
  menu_layer_set_callbacks(s_menu_layer, NULL, (MenuLayerCallbacks) {
    .get_num_rows = menu_num_rows,
    .draw_row = menu_draw_row,
    .select_click = menu_select,
  });
#ifdef PBL_COLOR
  menu_layer_set_highlight_colors(s_menu_layer, GColorCobaltBlue, GColorWhite);
#endif
  menu_layer_set_click_config_onto_window(s_menu_layer, window);
  layer_add_child(root, menu_layer_get_layer(s_menu_layer));
}

static void menu_window_unload(Window *window) {
  menu_layer_destroy(s_menu_layer);
}

// ---------------------------------------------------------------- app

static void init(void) {
  s_menu_window = window_create();
  window_set_window_handlers(s_menu_window, (WindowHandlers) {
    .load = menu_window_load,
    .unload = menu_window_unload,
  });

  s_text_window = window_create();
  window_set_window_handlers(s_text_window, (WindowHandlers) {
    .load = text_window_load,
    .unload = text_window_unload,
  });

  s_dictation = dictation_session_create(DICT_BUF_SIZE, dictation_cb, NULL);

  app_message_register_inbox_received(inbox_received);
  app_message_register_outbox_failed(outbox_failed);
  uint32_t inbox = app_message_inbox_size_maximum();
  if (inbox > TEXT_BUF_SIZE) inbox = TEXT_BUF_SIZE;
  uint32_t outbox = app_message_outbox_size_maximum();
  if (outbox > DICT_BUF_SIZE + 128) outbox = DICT_BUF_SIZE + 128;
  app_message_open(inbox, outbox);

  window_stack_push(s_menu_window, true);
}

static void deinit(void) {
  if (s_listen != LISTEN_IDLE) mic_stream_stop();
  if (s_dictation) dictation_session_destroy(s_dictation);
  window_destroy(s_text_window);
  window_destroy(s_menu_window);
}

int main(void) {
  init();
  app_event_loop();
  deinit();
}
