// Home Mind for Pebble: the watch side.
//
// The main screen is a card for right now (time of day, where you are) with the
// things you can do under it. Talk streams the watch microphone to the phone,
// which has Home Assistant's own speech-to-text write it down and sends it to
// the Home Mind agent (on firmware without the mic stream, system dictation is
// used). Timers run here on the watch: they count down on the card, buzz your
// wrist when they end, and still go off if you close the app.
#include <pebble.h>
#include "mic_stream.h"

// Commands to the phone (must match src/pkjs/index.js)
#define CMD_REFRESH 1
#define CMD_ASK 2
#define CMD_ACT 3
#define CMD_STREAM_BEGIN 4
#define CMD_STREAM_END 5
#define CMD_STREAM_CANCEL 6
#define CMD_RESET 7

// TimerOp from the phone
#define TOP_START 1
#define TOP_CANCEL 2
#define TOP_STATUS 3

// What a voice turn is for (sent to the phone as Kind)
typedef enum {
  KIND_ASK = 0, KIND_REMEMBER, KIND_IDEA, KIND_JOURNAL, KIND_REMINDER, KIND_EVENT, KIND_TIMER, KIND_THINK
} VoiceKind;

typedef enum { LISTEN_IDLE, LISTEN_ASKING, LISTEN_STREAMING } ListenState;

#define MAX_ACTIONS 10
#define LABEL_LEN 32
#define REPLY_BUF 3072
#define DICT_BUF 1024
#define WAVE_BARS 40
#define WAVE_HEIGHT 60
#define STREAM_ANSWER_TIMEOUT_MS 5000
#define REPLY_TIMEOUT_MS 150000
#define CARD_W 200

#define MAX_TIMERS 6
#define TIMER_NAME_LEN 24

// Persistent storage keys
#define P_CARD 10
#define P_ACTIONS 11
#define P_TIMERS_N 20
#define P_TIMERS 21

// ---------------------------------------------------------------- state

static Window *s_main_window;
static MenuLayer *s_main_menu;

static Window *s_reply_window;
static ScrollLayer *s_scroll;
static TextLayer *s_text;
static Layer *s_wave_layer;
static char s_reply[REPLY_BUF];
static bool s_waiting;          // a reply from the phone is on its way
static AppTimer *s_reply_timer;

static Window *s_create_window;
static MenuLayer *s_create_menu;
static Window *s_timers_window;
static MenuLayer *s_timers_menu;
static Window *s_picker_window;
static Layer *s_picker_layer;
static int s_picker_min = 5;
static Window *s_alert_window;
static Layer *s_alert_layer;
static char s_alert_name[64];
static AppTimer *s_alert_buzz;
static int s_alert_buzzes;

// The card
typedef struct {
  char title[32];
  char facts[48];
  char sub[72];
  int32_t theme;
} Card;
static Card s_card = { "Home Mind", "Connecting", "to your phone", 6 };
static char s_actions_raw[256];
static char s_act_kind[MAX_ACTIONS];
static char s_act_label[MAX_ACTIONS][LABEL_LEN];
static int s_act_count;
static char s_toast[64];
static AppTimer *s_toast_timer;

// Voice
static DictationSession *s_dictation;
static VoiceKind s_dict_kind;
static bool s_phone_can_stream, s_phone_stream_known, s_stream_refused;
static char s_voice_status[96] = "No voice attempt yet";
static ListenState s_listen = LISTEN_IDLE;
static VoiceKind s_stream_kind;
static AppTimer *s_listen_timer, *s_tick_timer;
static int s_listen_seconds;
static uint8_t s_wave[WAVE_BARS];
static int s_wave_head;

// Timers
typedef struct {
  int32_t end;      // epoch seconds
  int32_t secs;     // length it was set for
  int32_t wakeup;   // WakeupId, or -1
  char name[TIMER_NAME_LEN];
} HmTimer;
static HmTimer s_timers[MAX_TIMERS];
static int s_ntimers;
static bool s_second_ticks;

static void start_voice(VoiceKind kind);
static void reload_menus(void);

// ---------------------------------------------------------------- helpers

static GColor theme_bg(int32_t t) {
  switch (t) {
    case 0: return GColorChromeYellow;   // morning
    case 1: return GColorPictonBlue;     // day
    case 2: return GColorRajah;          // evening
    case 3: return GColorIndigo;         // wind-down
    case 4: return GColorOxfordBlue;     // night
    case 5: return GColorIslamicGreen;   // away
    default: return GColorDarkGray;      // setup
  }
}

static bool theme_dark(int32_t t) { return t >= 3; }

static GColor theme_fg(int32_t t) { return theme_dark(t) ? GColorWhite : GColorBlack; }

static void copy_str(char *dst, const char *src, size_t size) {
  strncpy(dst, src ? src : "", size - 1);
  dst[size - 1] = '\0';
}

static char lower_ch(char c) { return (c >= 'A' && c <= 'Z') ? c + 32 : c; }

static bool contains_ci(const char *hay, const char *needle) {
  if (!needle[0]) return true;
  for (; *hay; hay++) {
    const char *h = hay, *n = needle;
    while (*h && *n && lower_ch(*h) == lower_ch(*n)) { h++; n++; }
    if (!*n) return true;
  }
  return false;
}

// "10 min", "1 h 30 min", "45 s"
static void fmt_len(char *buf, size_t size, int32_t secs) {
  int32_t h = secs / 3600, m = (secs % 3600) / 60, s = secs % 60;
  if (h && m) snprintf(buf, size, "%d h %d min", (int)h, (int)m);
  else if (h) snprintf(buf, size, "%d h", (int)h);
  else if (m && s) snprintf(buf, size, "%d min %d s", (int)m, (int)s);
  else if (m) snprintf(buf, size, "%d min", (int)m);
  else snprintf(buf, size, "%d s", (int)s);
}

// "4:32" or "1:04:32"
static void fmt_left(char *buf, size_t size, int32_t secs) {
  if (secs < 0) secs = 0;
  if (secs >= 3600) {
    snprintf(buf, size, "%d:%02d:%02d", (int)(secs / 3600), (int)((secs / 60) % 60), (int)(secs % 60));
  } else {
    snprintf(buf, size, "%d:%02d", (int)(secs / 60), (int)(secs % 60));
  }
}

// ---------------------------------------------------------------- touch (Pebble Time 2)
// Menus get taps and swipes from the system's touch navigation. The other
// screens read the touchscreen themselves: a tap, a drag up or down, or a
// swipe to the right to go back.

typedef void (*TapFn)(GPoint p);
typedef void (*DragFn)(int16_t dy);
typedef void (*BackFn)(void);

#if defined(PBL_TOUCH)
#define TOUCH_SLOP 10
static struct { GPoint start, last; bool down, moved; } s_touch;
static bool s_touch_unarmed_ok;   // the timer alert takes any touch
static TapFn s_on_tap;
static DragFn s_on_drag;
static BackFn s_on_back;

static int16_t iabs(int16_t v) { return v < 0 ? -v : v; }

static void touch_handler(const TouchEvent *e, void *ctx) {
  GPoint p = GPoint(e->x, e->y);
  switch (e->type) {
    case TouchEvent_Touchdown:
      // A brush against a sleeping screen isn't a tap, except to stop a timer alert.
      if (e->non_navigational && !s_touch_unarmed_ok) { s_touch.down = false; break; }
      s_touch.start = s_touch.last = p;
      s_touch.down = true;
      s_touch.moved = false;
      break;
    case TouchEvent_PositionUpdate:
      if (!s_touch.down) break;
      if (iabs(p.x - s_touch.start.x) > TOUCH_SLOP || iabs(p.y - s_touch.start.y) > TOUCH_SLOP) s_touch.moved = true;
      if (s_touch.moved && s_on_drag) s_on_drag(p.y - s_touch.last.y);
      s_touch.last = p;
      break;
    case TouchEvent_Liftoff: {
      if (!s_touch.down) break;
      s_touch.down = false;
      int16_t dx = p.x - s_touch.start.x, dy = p.y - s_touch.start.y;
      if (!s_touch.moved && iabs(dx) <= TOUCH_SLOP && iabs(dy) <= TOUCH_SLOP) {
        if (s_on_tap) s_on_tap(p);
      } else if (dx > 60 && iabs(dy) < 45 && s_on_back) {
        s_on_back();
      }
      break;
    }
  }
}

static void touch_on(TapFn tap, DragFn drag, BackFn back) {
  s_touch_unarmed_ok = false;
  s_on_tap = tap;
  s_on_drag = drag;
  s_on_back = back;
  s_touch.down = false;
  if (touch_service_is_enabled()) touch_service_subscribe(touch_handler, NULL);
}

static void touch_off(void) {
  s_on_tap = NULL;
  s_on_drag = NULL;
  s_on_back = NULL;
  touch_service_unsubscribe();
}

static bool touch_ready(void) { return touch_service_is_enabled(); }
#else
#define touch_on(a, b, c) do { (void)(a); (void)(b); (void)(c); } while (0)
#define touch_off() do { } while (0)
#define touch_ready() (false)
#endif

// ---------------------------------------------------------------- phone

static bool send_cmd(int32_t cmd, int32_t action, int32_t kind, const char *text) {
  DictionaryIterator *it;
  if (app_message_outbox_begin(&it) != APP_MSG_OK) return false;
  dict_write_int32(it, MESSAGE_KEY_Cmd, cmd);
  if (action >= 0) dict_write_int32(it, MESSAGE_KEY_ActionId, action);
  if (kind >= 0) dict_write_int32(it, MESSAGE_KEY_Kind, kind);
  if (text) dict_write_cstring(it, MESSAGE_KEY_Text, text);
  return app_message_outbox_send() == APP_MSG_OK;
}

// ---------------------------------------------------------------- reply screen

static void layout_reply(void) {
  if (!s_text) return;
  GRect b = layer_get_bounds(window_get_root_layer(s_reply_window));
  const int16_t pad = 6;
  layer_set_frame(text_layer_get_layer(s_text), GRect(pad, 2, b.size.w - 2 * pad, 4000));
  text_layer_set_text(s_text, s_reply);
  GSize size = text_layer_get_content_size(s_text);
  int16_t h = size.h + 24;
  if (h < b.size.h) h = b.size.h;
  layer_set_frame(text_layer_get_layer(s_text), GRect(pad, 2, b.size.w - 2 * pad, h));
  scroll_layer_set_content_size(s_scroll, GSize(b.size.w, h));
  scroll_layer_set_content_offset(s_scroll, GPointZero, false);
}

static void show_reply(const char *text) {
  if (text != s_reply) copy_str(s_reply, text, sizeof(s_reply));
  if (!window_stack_contains_window(s_reply_window)) {
    window_stack_push(s_reply_window, true);
  } else {
    layout_reply();
  }
}

static void reply_timeout(void *ctx) {
  s_reply_timer = NULL;
  if (!s_waiting) return;
  s_waiting = false;
  show_reply("No answer from the phone after 2.5 minutes.\n\nThe Pebble app may be paused in the background. "
             "Open it on your phone and try again.");
}

static void expect_reply(void) {
  s_waiting = true;
  if (s_reply_timer) app_timer_cancel(s_reply_timer);
  s_reply_timer = app_timer_register(REPLY_TIMEOUT_MS, reply_timeout, NULL);
}

static void reply_done(void) {
  s_waiting = false;
  if (s_reply_timer) { app_timer_cancel(s_reply_timer); s_reply_timer = NULL; }
}

static void phone_unreachable(void) {
  reply_done();
  show_reply("Couldn't reach your phone.\n\nIs the Pebble app open and Bluetooth on?");
}

// Send something to ask and show it while waiting.
static void ask_text(const char *shown, int32_t action, int32_t kind, const char *text) {
  if (!send_cmd(CMD_ASK, action, kind, text)) { phone_unreachable(); return; }
  static char buf[DICT_BUF + 32];
  snprintf(buf, sizeof(buf), "%s\n\nThinking...", shown);
  show_reply(buf);
  expect_reply();
}

// ---------------------------------------------------------------- toast

static void toast_clear(void *ctx) {
  s_toast_timer = NULL;
  s_toast[0] = '\0';
  if (s_main_menu) menu_layer_reload_data(s_main_menu);
}

static void toast(const char *text) {
  copy_str(s_toast, text, sizeof(s_toast));
  if (s_toast_timer) app_timer_cancel(s_toast_timer);
  s_toast_timer = app_timer_register(4000, toast_clear, NULL);
  if (s_main_menu) menu_layer_reload_data(s_main_menu);
}

// ---------------------------------------------------------------- timers

static void save_timers(void) {
  persist_write_int(P_TIMERS_N, s_ntimers);
  if (s_ntimers) persist_write_data(P_TIMERS, s_timers, sizeof(HmTimer) * s_ntimers);
}

static void load_timers(void) {
  s_ntimers = persist_exists(P_TIMERS_N) ? persist_read_int(P_TIMERS_N) : 0;
  if (s_ntimers < 0 || s_ntimers > MAX_TIMERS) s_ntimers = 0;
  if (s_ntimers) persist_read_data(P_TIMERS, s_timers, sizeof(HmTimer) * s_ntimers);
}

static void tick_handler(struct tm *t, TimeUnits changed);

static void update_ticks(void) {
  bool want = s_ntimers > 0;
  if (want == s_second_ticks) return;
  s_second_ticks = want;
  tick_timer_service_subscribe(want ? SECOND_UNIT : MINUTE_UNIT, tick_handler);
}

// The OS allows one wakeup per minute across all apps, so a timer that lands
// on a taken minute is scheduled a little later. While the app is open the
// countdown here fires it on time anyway.
static int32_t schedule_wakeup(int32_t end, int32_t cookie) {
  for (int i = 0; i < 4; i++) {
    WakeupId id = wakeup_schedule((time_t)(end + i * 61), cookie, true);
    if (id >= 0) return id;
    if (id != E_RANGE) break;
  }
  return -1;
}

static bool timer_add(int32_t secs, const char *name) {
  if (secs <= 0) return false;
  if (s_ntimers >= MAX_TIMERS) return false;
  HmTimer t;
  t.secs = secs;
  t.end = (int32_t)time(NULL) + secs;
  copy_str(t.name, (name && name[0]) ? name : "Timer", sizeof(t.name));
  t.wakeup = schedule_wakeup(t.end, t.end);
  // Keep the list soonest first.
  int i = s_ntimers;
  while (i > 0 && s_timers[i - 1].end > t.end) { s_timers[i] = s_timers[i - 1]; i--; }
  s_timers[i] = t;
  s_ntimers++;
  save_timers();
  update_ticks();
  reload_menus();
  return true;
}

static void timer_remove(int i) {
  if (i < 0 || i >= s_ntimers) return;
  if (s_timers[i].wakeup >= 0) wakeup_cancel(s_timers[i].wakeup);
  for (int j = i; j < s_ntimers - 1; j++) s_timers[j] = s_timers[j + 1];
  s_ntimers--;
  save_timers();
  update_ticks();
  reload_menus();
}

// Cancels by name ("" = the soonest, "all" = every one). Returns how many.
static int timer_cancel(const char *name, char *which, size_t which_size) {
  which[0] = '\0';
  if (!s_ntimers) return 0;
  if (strcmp(name, "all") == 0) {
    int n = s_ntimers;
    while (s_ntimers) timer_remove(0);
    snprintf(which, which_size, "all %d timer%s", n, n == 1 ? "" : "s");
    return n;
  }
  for (int i = 0; i < s_ntimers; i++) {
    if (!name[0] || contains_ci(s_timers[i].name, name)) {
      snprintf(which, which_size, "%s", s_timers[i].name);
      timer_remove(i);
      return 1;
    }
  }
  return 0;
}

// ---- alert when a timer ends

static const uint32_t ALERT_SEGMENTS[] = { 500, 200, 500, 200, 800 };

static void alert_buzz(void *ctx) {
  s_alert_buzz = NULL;
  if (!window_stack_contains_window(s_alert_window)) return;
  vibes_enqueue_custom_pattern((VibePattern) { .durations = ALERT_SEGMENTS,
                                               .num_segments = ARRAY_LENGTH(ALERT_SEGMENTS) });
  if (++s_alert_buzzes < 12) s_alert_buzz = app_timer_register(4000, alert_buzz, NULL);
}

static void alert_stop(void) {
  if (s_alert_buzz) { app_timer_cancel(s_alert_buzz); s_alert_buzz = NULL; }
  vibes_cancel();
}

static void alert_update(Layer *layer, GContext *ctx) {
  GRect b = layer_get_bounds(layer);
  graphics_context_set_fill_color(ctx, GColorRed);
  graphics_fill_rect(ctx, b, 0, GCornerNone);
  graphics_context_set_text_color(ctx, GColorWhite);
  graphics_draw_text(ctx, "Time's up", fonts_get_system_font(FONT_KEY_GOTHIC_28_BOLD),
                     GRect(8, 24, b.size.w - 16, 34), GTextOverflowModeTrailingEllipsis,
                     GTextAlignmentCenter, NULL);
  graphics_draw_text(ctx, s_alert_name, fonts_get_system_font(FONT_KEY_GOTHIC_24_BOLD),
                     GRect(8, 62, b.size.w - 16, 90), GTextOverflowModeWordWrap,
                     GTextAlignmentCenter, NULL);
  // The bottom bar is the "1 more minute" button (Down, or tap it).
  GRect bar = GRect(10, b.size.h - 46, b.size.w - 20, 36);
  graphics_context_set_fill_color(ctx, GColorWhite);
  graphics_fill_rect(ctx, bar, 8, GCornersAll);
  graphics_context_set_text_color(ctx, GColorRed);
  graphics_draw_text(ctx, "+1 minute", fonts_get_system_font(FONT_KEY_GOTHIC_24_BOLD),
                     GRect(bar.origin.x, bar.origin.y + 1, bar.size.w, 30), GTextOverflowModeTrailingEllipsis,
                     GTextAlignmentCenter, NULL);
  graphics_context_set_text_color(ctx, GColorWhite);
  graphics_draw_text(ctx, touch_ready() ? "Tap or Select: done" : "Select: done  Down: +1",
                     fonts_get_system_font(FONT_KEY_GOTHIC_18), GRect(8, b.size.h - 70, b.size.w - 16, 22),
                     GTextOverflowModeTrailingEllipsis, GTextAlignmentCenter, NULL);
}

static void alert_done(ClickRecognizerRef r, void *ctx) {
  alert_stop();
  window_stack_remove(s_alert_window, true);
}

static void alert_snooze(ClickRecognizerRef r, void *ctx) {
  alert_stop();
  char name[TIMER_NAME_LEN];
  copy_str(name, s_alert_name, sizeof(name));
  char *nl = strchr(name, '\n');
  if (nl) *nl = '\0';
  timer_add(60, name);
  window_stack_remove(s_alert_window, true);
  toast("1 more minute");
}

static void alert_tap(GPoint p) {
  GRect b = layer_get_bounds(s_alert_layer);
  if (p.y >= b.size.h - 50) alert_snooze(NULL, NULL);
  else alert_done(NULL, NULL);
}

static void alert_appear(Window *w) {
  touch_on(alert_tap, NULL, NULL);
#if defined(PBL_TOUCH)
  s_touch_unarmed_ok = true;
#endif
}

static void alert_clicks(void *ctx) {
  window_single_click_subscribe(BUTTON_ID_SELECT, alert_done);
  window_single_click_subscribe(BUTTON_ID_BACK, alert_done);
  window_single_click_subscribe(BUTTON_ID_UP, alert_done);
  window_single_click_subscribe(BUTTON_ID_DOWN, alert_snooze);
}

static void alert_load(Window *w) {
  Layer *root = window_get_root_layer(w);
  s_alert_layer = layer_create(layer_get_bounds(root));
  layer_set_update_proc(s_alert_layer, alert_update);
  layer_add_child(root, s_alert_layer);
}

static void alert_unload(Window *w) {
  alert_stop();
  layer_destroy(s_alert_layer);
  s_alert_layer = NULL;
}

static void show_alert(const char *names) {
  copy_str(s_alert_name, names, sizeof(s_alert_name));
  light_enable_interaction();
  s_alert_buzzes = 0;
  if (window_stack_contains_window(s_alert_window)) {
    layer_mark_dirty(s_alert_layer);
  } else {
    window_stack_push(s_alert_window, true);
  }
  if (s_alert_buzz) app_timer_cancel(s_alert_buzz);
  s_alert_buzz = NULL;
  alert_buzz(NULL);
}

// Fires every timer that has ended, in one alert.
static void fire_due(void) {
  int32_t now = (int32_t)time(NULL);
  char names[64] = "";
  int n = 0;
  while (s_ntimers && s_timers[0].end <= now) {
    if (n < 3) {
      size_t len = strlen(names);
      snprintf(names + len, sizeof(names) - len, "%s%s", len ? "\n" : "", s_timers[0].name);
    }
    n++;
    timer_remove(0);             // also cancels its wakeup if the countdown here got there first
  }
  if (n) show_alert(names);
}

static void wakeup_handler(WakeupId id, int32_t cookie) {
  fire_due();
}

// ---------------------------------------------------------------- card actions

static void parse_actions(const char *raw) {
  s_act_count = 0;
  const char *p = raw;
  while (*p && s_act_count < MAX_ACTIONS) {
    const char *e = strchr(p, '\n');
    size_t len = e ? (size_t)(e - p) : strlen(p);
    if (len > 1) {
      s_act_kind[s_act_count] = p[0];
      size_t l = len - 1 < LABEL_LEN - 1 ? len - 1 : LABEL_LEN - 1;
      memcpy(s_act_label[s_act_count], p + 1, l);
      s_act_label[s_act_count][l] = '\0';
      s_act_count++;
    }
    if (!e) break;
    p = e + 1;
  }
}

static void save_card(void) {
  persist_write_data(P_CARD, &s_card, sizeof(s_card));
  persist_write_string(P_ACTIONS, s_actions_raw);
}

static void load_card(void) {
  if (persist_exists(P_CARD)) persist_read_data(P_CARD, &s_card, sizeof(s_card));
  if (persist_exists(P_ACTIONS)) persist_read_string(P_ACTIONS, s_actions_raw, sizeof(s_actions_raw));
  else copy_str(s_actions_raw, "vTalk to Home Mind\nfRefresh", sizeof(s_actions_raw));
  parse_actions(s_actions_raw);
}

// Main menu rows: phone actions, with Create added after Talk, then Timers and Voice check.
typedef enum { ROW_ACTION, ROW_CREATE, ROW_TIMERS, ROW_VOICE } RowType;

static int main_rows(void) { return s_act_count + 3; }

static RowType main_row(int row, int *action) {
  // Talk is always the phone's first action; Create sits right under it.
  int talk = (s_act_count > 0 && s_act_kind[0] == 'v') ? 1 : 0;
  if (row < talk) { *action = row; return ROW_ACTION; }
  if (row == talk) return ROW_CREATE;
  int a = row - 1;
  if (a < s_act_count) { *action = a; return ROW_ACTION; }
  if (a == s_act_count) return ROW_TIMERS;
  return ROW_VOICE;
}

static void request_refresh(void) {
  if (send_cmd(CMD_REFRESH, -1, -1, NULL)) toast("Refreshing");
  else toast("Couldn't reach your phone");
}

static void run_action(int i) {
  char kind = s_act_kind[i];
  switch (kind) {
    case 'v': start_voice(KIND_ASK); break;
    case 'r': start_voice(KIND_REMEMBER); break;
    case 'a': {
      static char shown[LABEL_LEN + 4];
      snprintf(shown, sizeof(shown), "%s", s_act_label[i]);
      ask_text(shown, i, KIND_ASK, NULL);
      break;
    }
    case 'p':
      if (send_cmd(CMD_ACT, i, -1, NULL)) toast("Working on it");
      else toast("Couldn't reach your phone");
      break;
    case 'f': request_refresh(); break;
    default: break;
  }
}

static void show_voice_check(void) {
  static char buf[400];
  WatchInfoVersion v = watch_info_get_firmware_version();
  snprintf(buf, sizeof(buf),
           "Voice check\n\nFirmware: %d.%d.%d\nWatch mic stream: %s\nPhone can stream: %s\n\nLast: %s",
           v.major, v.minor, v.patch, mic_stream_available() ? "yes" : "no",
           !s_phone_stream_known ? "no answer" : (s_phone_can_stream ? "yes" : "no (needs Pebble app 1.16+)"),
           s_voice_status);
  show_reply(buf);
}

// ---------------------------------------------------------------- main menu

static uint16_t main_sections(MenuLayer *m, void *ctx) { return 1; }

static uint16_t main_num_rows(MenuLayer *m, uint16_t section, void *ctx) { return main_rows(); }

// Where things go on the card; its height follows what it says.
typedef struct { GFont big; int16_t facts_h, sub_y, sub_h, strip, height; } CardLayout;

static CardLayout card_layout(int16_t w) {
  CardLayout c;
  GRect fr = GRect(6, 18, w - 12, 64);
  c.big = fonts_get_system_font(FONT_KEY_GOTHIC_28_BOLD);
  GSize fs = graphics_text_layout_get_content_size(s_card.facts, c.big, fr, GTextOverflowModeWordWrap,
                                                   GTextAlignmentLeft);
  if (fs.h > 36) {
    c.big = fonts_get_system_font(FONT_KEY_GOTHIC_24_BOLD);
    fs = graphics_text_layout_get_content_size(s_card.facts, c.big, fr, GTextOverflowModeWordWrap,
                                               GTextAlignmentLeft);
  }
  c.facts_h = fs.h < 30 ? 30 : fs.h;
  c.sub_y = 18 + c.facts_h + 4;
  const char *sub = s_toast[0] ? s_toast : s_card.sub;
  GFont sf = fonts_get_system_font(s_toast[0] ? FONT_KEY_GOTHIC_18_BOLD : FONT_KEY_GOTHIC_18);
  c.sub_h = sub[0] ? graphics_text_layout_get_content_size(sub, sf, GRect(0, 0, w - 12, 44),
                                                          GTextOverflowModeWordWrap, GTextAlignmentLeft).h + 4 : 0;
  c.strip = s_ntimers ? 22 : 0;
  c.height = c.sub_y + c.sub_h + 4 + c.strip;
  return c;
}

static int16_t main_header_h(MenuLayer *m, uint16_t section, void *ctx) { return card_layout(CARD_W).height; }

static int16_t main_cell_h(MenuLayer *m, MenuIndex *idx, void *ctx) { return 44; }

static void draw_header(GContext *ctx, const Layer *cell, uint16_t section, void *data) {
  GRect b = layer_get_bounds(cell);
  int16_t w = b.size.w;
  graphics_context_set_fill_color(ctx, theme_bg(s_card.theme));
  graphics_fill_rect(ctx, b, 0, GCornerNone);
  graphics_context_set_text_color(ctx, theme_fg(s_card.theme));

  char clock[10];
  clock_copy_time_string(clock, sizeof(clock));
  GFont small_bold = fonts_get_system_font(FONT_KEY_GOTHIC_18_BOLD);
  graphics_draw_text(ctx, clock, small_bold, GRect(w - 70, 0, 64, 22),
                     GTextOverflowModeTrailingEllipsis, GTextAlignmentRight, NULL);
  graphics_draw_text(ctx, s_card.title, small_bold, GRect(6, 0, w - 76, 22),
                     GTextOverflowModeTrailingEllipsis, GTextAlignmentLeft, NULL);

  // The one big thing, then the short line under it.
  CardLayout c = card_layout(w);
  graphics_draw_text(ctx, s_card.facts, c.big, GRect(6, 18, w - 12, c.facts_h + 4),
                     GTextOverflowModeTrailingEllipsis, GTextAlignmentLeft, NULL);
  const char *sub = s_toast[0] ? s_toast : s_card.sub;
  GFont sub_font = fonts_get_system_font(s_toast[0] ? FONT_KEY_GOTHIC_18_BOLD : FONT_KEY_GOTHIC_18);
  if (c.sub_h) {
    graphics_draw_text(ctx, sub, sub_font, GRect(6, c.sub_y, w - 12, c.sub_h),
                       GTextOverflowModeTrailingEllipsis, GTextAlignmentLeft, NULL);
  }
  int16_t strip = c.strip;

  if (s_ntimers) {
    // The soonest timer, counting down.
    char left[16], line[56];
    fmt_left(left, sizeof(left), s_timers[0].end - (int32_t)time(NULL));
    if (s_ntimers > 1) snprintf(line, sizeof(line), "%s %s  +%d", s_timers[0].name, left, s_ntimers - 1);
    else snprintf(line, sizeof(line), "%s %s", s_timers[0].name, left);
    GRect sr = GRect(0, b.size.h - strip, w, strip);
    graphics_context_set_fill_color(ctx, theme_fg(s_card.theme));
    graphics_fill_rect(ctx, sr, 0, GCornerNone);
    graphics_context_set_text_color(ctx, theme_bg(s_card.theme));
    graphics_draw_text(ctx, line, small_bold, GRect(6, sr.origin.y - 1, w - 12, strip),
                       GTextOverflowModeTrailingEllipsis, GTextAlignmentLeft, NULL);
  }
}

static const char *action_sub(char kind) {
  switch (kind) {
    case 'v': return "Or hold Select anywhere";
    case 'r': return "Say it, it's kept";
    case 'a': return "Ask Home Mind";
    case 'f': return "Update this card";
    default: return NULL;
  }
}

static void draw_main_row(GContext *ctx, const Layer *cell, MenuIndex *idx, void *data) {
  int a = 0;
  static char sub[32];
  switch (main_row(idx->row, &a)) {
    case ROW_ACTION:
      menu_cell_basic_draw(ctx, cell, s_act_label[a], action_sub(s_act_kind[a]), NULL);
      break;
    case ROW_CREATE:
      menu_cell_basic_draw(ctx, cell, "Create", "Timer, reminder, event...", NULL);
      break;
    case ROW_TIMERS:
      if (s_ntimers) snprintf(sub, sizeof(sub), "%d running", s_ntimers);
      else snprintf(sub, sizeof(sub), "None running");
      menu_cell_basic_draw(ctx, cell, "Timers", sub, NULL);
      break;
    case ROW_VOICE:
      menu_cell_basic_draw(ctx, cell, "Voice check", "Mic and phone status", NULL);
      break;
  }
}

static void main_select(MenuLayer *m, MenuIndex *idx, void *ctx) {
  int a = 0;
  switch (main_row(idx->row, &a)) {
    case ROW_ACTION: run_action(a); break;
    case ROW_CREATE: window_stack_push(s_create_window, true); break;
    case ROW_TIMERS: window_stack_push(s_timers_window, true); break;
    case ROW_VOICE: show_voice_check(); break;
  }
}

static void main_long(MenuLayer *m, MenuIndex *idx, void *ctx) { start_voice(KIND_ASK); }

static void apply_highlight(void) {
  if (!s_main_menu) return;
  menu_layer_set_highlight_colors(s_main_menu, theme_dark(s_card.theme) ? GColorCobaltBlue : GColorBlack,
                                  GColorWhite);
}

static void main_load(Window *w) {
  Layer *root = window_get_root_layer(w);
  s_main_menu = menu_layer_create(layer_get_bounds(root));
  menu_layer_set_callbacks(s_main_menu, NULL, (MenuLayerCallbacks) {
    .get_num_sections = main_sections,
    .get_num_rows = main_num_rows,
    .get_header_height = main_header_h,
    .get_cell_height = main_cell_h,
    .draw_header = draw_header,
    .draw_row = draw_main_row,
    .select_click = main_select,
    .select_long_click = main_long,
  });
  apply_highlight();
  menu_layer_set_click_config_onto_window(s_main_menu, w);
  layer_add_child(root, menu_layer_get_layer(s_main_menu));
}

static void menu_appear(Window *w) { touch_off(); }

static void main_unload(Window *w) {
  menu_layer_destroy(s_main_menu);
  s_main_menu = NULL;
}

// ---------------------------------------------------------------- create menu

typedef struct { const char *title; const char *sub; int kind; } CreateItem;
#define CREATE_PICK -1
static const CreateItem CREATE_ITEMS[] = {
  { "Think about it", "Answer comes to your phone", KIND_THINK },
  { "Timer", "Pick the minutes", CREATE_PICK },
  { "Timer by voice", "\"Pasta, 12 minutes\"", KIND_TIMER },
  { "Reminder", "\"Call mom at 5\"", KIND_REMINDER },
  { "Calendar event", "\"Dentist Friday at 3\"", KIND_EVENT },
  { "Remember", "A fact for Home Mind", KIND_REMEMBER },
  { "Idea", "Saved to your ideas", KIND_IDEA },
  { "Journal", "Talk as long as you like", KIND_JOURNAL },
};
#define CREATE_COUNT ((int)ARRAY_LENGTH(CREATE_ITEMS))

static uint16_t create_rows(MenuLayer *m, uint16_t s, void *ctx) { return CREATE_COUNT; }

static void create_draw(GContext *ctx, const Layer *cell, MenuIndex *idx, void *data) {
  menu_cell_basic_draw(ctx, cell, CREATE_ITEMS[idx->row].title, CREATE_ITEMS[idx->row].sub, NULL);
}

static void create_select(MenuLayer *m, MenuIndex *idx, void *ctx) {
  int kind = CREATE_ITEMS[idx->row].kind;
  if (kind == CREATE_PICK) {
    window_stack_push(s_picker_window, true);
    return;
  }
  window_stack_remove(s_create_window, false);   // Back from the answer goes to the card
  start_voice((VoiceKind)kind);
}

static void create_load(Window *w) {
  Layer *root = window_get_root_layer(w);
  s_create_menu = menu_layer_create(layer_get_bounds(root));
  menu_layer_set_callbacks(s_create_menu, NULL, (MenuLayerCallbacks) {
    .get_num_rows = create_rows,
    .draw_row = create_draw,
    .select_click = create_select,
  });
  menu_layer_set_highlight_colors(s_create_menu, GColorCobaltBlue, GColorWhite);
  menu_layer_set_click_config_onto_window(s_create_menu, w);
  layer_add_child(root, menu_layer_get_layer(s_create_menu));
}

static void create_unload(Window *w) {
  menu_layer_destroy(s_create_menu);
  s_create_menu = NULL;
}

// ---------------------------------------------------------------- timers list

static uint16_t timers_rows(MenuLayer *m, uint16_t s, void *ctx) { return 2 + s_ntimers; }

static void timers_draw(GContext *ctx, const Layer *cell, MenuIndex *idx, void *data) {
  if (idx->row == 0) { menu_cell_basic_draw(ctx, cell, "New timer", "Pick the minutes", NULL); return; }
  if (idx->row == 1) { menu_cell_basic_draw(ctx, cell, "New by voice", "\"Tea, 4 minutes\"", NULL); return; }
  int i = idx->row - 2;
  if (i >= s_ntimers) return;
  char left[16];
  static char sub[48];
  fmt_left(left, sizeof(left), s_timers[i].end - (int32_t)time(NULL));
  snprintf(sub, sizeof(sub), "%s left  Select: cancel", left);
  menu_cell_basic_draw(ctx, cell, s_timers[i].name, sub, NULL);
}

static void timers_select(MenuLayer *m, MenuIndex *idx, void *ctx) {
  if (idx->row == 0) { window_stack_push(s_picker_window, true); return; }
  if (idx->row == 1) { start_voice(KIND_TIMER); return; }
  int i = idx->row - 2;
  if (i < s_ntimers) {
    timer_remove(i);
    vibes_short_pulse();
  }
}

static void timers_load(Window *w) {
  Layer *root = window_get_root_layer(w);
  s_timers_menu = menu_layer_create(layer_get_bounds(root));
  menu_layer_set_callbacks(s_timers_menu, NULL, (MenuLayerCallbacks) {
    .get_num_rows = timers_rows,
    .draw_row = timers_draw,
    .select_click = timers_select,
  });
  menu_layer_set_highlight_colors(s_timers_menu, GColorCobaltBlue, GColorWhite);
  menu_layer_set_click_config_onto_window(s_timers_menu, w);
  layer_add_child(root, menu_layer_get_layer(s_timers_menu));
}

static void timers_unload(Window *w) {
  menu_layer_destroy(s_timers_menu);
  s_timers_menu = NULL;
}

static void reload_menus(void) {
  if (s_main_menu) menu_layer_reload_data(s_main_menu);
  if (s_timers_menu) menu_layer_reload_data(s_timers_menu);
}

// ---------------------------------------------------------------- minutes picker

static void picker_update(Layer *layer, GContext *ctx) {
  GRect b = layer_get_bounds(layer);
  graphics_context_set_fill_color(ctx, GColorCobaltBlue);
  graphics_fill_rect(ctx, b, 0, GCornerNone);
  graphics_context_set_text_color(ctx, GColorWhite);
  graphics_draw_text(ctx, "New timer", fonts_get_system_font(FONT_KEY_GOTHIC_18_BOLD),
                     GRect(0, 2, b.size.w, 22), GTextOverflowModeTrailingEllipsis, GTextAlignmentCenter, NULL);
  // + above the number, - below it: Up/Down or a tap. The number itself starts it.
  GFont sign = fonts_get_system_font(FONT_KEY_GOTHIC_28_BOLD);
  graphics_context_set_fill_color(ctx, GColorDukeBlue);
  graphics_fill_rect(ctx, GRect(70, 26, b.size.w - 140, 38), 8, GCornersAll);
  graphics_fill_rect(ctx, GRect(70, 150, b.size.w - 140, 38), 8, GCornersAll);
  graphics_draw_text(ctx, "+", sign, GRect(0, 28, b.size.w, 34), GTextOverflowModeTrailingEllipsis,
                     GTextAlignmentCenter, NULL);
  graphics_draw_text(ctx, "-", sign, GRect(0, 150, b.size.w, 34), GTextOverflowModeTrailingEllipsis,
                     GTextAlignmentCenter, NULL);
  char num[8];
  snprintf(num, sizeof(num), "%d", s_picker_min);
  graphics_draw_text(ctx, num, fonts_get_system_font(FONT_KEY_BITHAM_42_BOLD),
                     GRect(0, 66, b.size.w, 50), GTextOverflowModeTrailingEllipsis, GTextAlignmentCenter, NULL);
  graphics_draw_text(ctx, s_picker_min == 1 ? "minute" : "minutes", fonts_get_system_font(FONT_KEY_GOTHIC_18),
                     GRect(0, 116, b.size.w, 24), GTextOverflowModeTrailingEllipsis, GTextAlignmentCenter, NULL);
  graphics_draw_text(ctx, touch_ready() ? "Select or tap the number: start" : "Select: start",
                     fonts_get_system_font(FONT_KEY_GOTHIC_18), GRect(0, b.size.h - 34, b.size.w, 24),
                     GTextOverflowModeTrailingEllipsis, GTextAlignmentCenter, NULL);
}

static int picker_step(int v, int dir) {
  if (dir > 0) return v >= 180 ? 180 : v + (v >= 30 ? 5 : 1);
  return v <= 1 ? 1 : v - (v > 30 ? 5 : 1);
}

static void picker_up(ClickRecognizerRef r, void *ctx) {
  s_picker_min = picker_step(s_picker_min, 1);
  layer_mark_dirty(s_picker_layer);
}

static void picker_down(ClickRecognizerRef r, void *ctx) {
  s_picker_min = picker_step(s_picker_min, -1);
  layer_mark_dirty(s_picker_layer);
}

static void picker_start(ClickRecognizerRef r, void *ctx) {
  char msg[40], len[16];
  fmt_len(len, sizeof(len), s_picker_min * 60);
  if (timer_add(s_picker_min * 60, "Timer")) snprintf(msg, sizeof(msg), "Timer set: %s", len);
  else snprintf(msg, sizeof(msg), "Already %d timers", MAX_TIMERS);
  vibes_short_pulse();
  window_stack_remove(s_picker_window, true);
  window_stack_remove(s_create_window, false);
  toast(msg);
}

static void picker_tap(GPoint p) {
  if (p.y < 66) picker_up(NULL, NULL);
  else if (p.y >= 146 && p.y < 194) picker_down(NULL, NULL);
  else if (p.y < 146) picker_start(NULL, NULL);
}

static void picker_back(void) { window_stack_remove(s_picker_window, true); }

static void picker_appear(Window *w) { touch_on(picker_tap, NULL, picker_back); }

static void picker_clicks(void *ctx) {
  window_single_repeating_click_subscribe(BUTTON_ID_UP, 120, picker_up);
  window_single_repeating_click_subscribe(BUTTON_ID_DOWN, 120, picker_down);
  window_single_click_subscribe(BUTTON_ID_SELECT, picker_start);
}

static void picker_load(Window *w) {
  Layer *root = window_get_root_layer(w);
  s_picker_layer = layer_create(layer_get_bounds(root));
  layer_set_update_proc(s_picker_layer, picker_update);
  layer_add_child(root, s_picker_layer);
}

static void picker_unload(Window *w) {
  layer_destroy(s_picker_layer);
  s_picker_layer = NULL;
}

// ---------------------------------------------------------------- voice

static const char *kind_name(VoiceKind k) {
  switch (k) {
    case KIND_REMEMBER: return "Remember";
    case KIND_IDEA: return "Idea";
    case KIND_JOURNAL: return "Journal";
    case KIND_REMINDER: return "Reminder";
    case KIND_EVENT: return "Calendar event";
    case KIND_TIMER: return "Timer";
    case KIND_THINK: return "Think about it";
    default: return "Home Mind";
  }
}

static const char *kind_hint(VoiceKind k) {
  switch (k) {
    case KIND_REMINDER: return "Say what and when.";
    case KIND_EVENT: return "Say what and when.";
    case KIND_TIMER: return "Say how long, and a name if you like.";
    case KIND_JOURNAL: return "Talk as long as you like.";
    case KIND_THINK: return "Ask something hard. A bigger model answers on your phone.";
    default: return "";
  }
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

static void wave_update(Layer *layer, GContext *ctx) {
  if (s_listen != LISTEN_STREAMING) return;
  GRect b = layer_get_bounds(layer);
  int16_t mid = b.size.h / 2;
  int16_t slot = b.size.w / WAVE_BARS;
  if (slot < 2) slot = 2;
  int16_t bar_w = slot > 3 ? slot - 2 : slot - 1;
  int16_t x0 = (b.size.w - slot * WAVE_BARS) / 2;
  graphics_context_set_fill_color(ctx, GColorCobaltBlue);
  for (int i = 0; i < WAVE_BARS; i++) {
    uint8_t level = s_wave[(s_wave_head + i) % WAVE_BARS];
    int16_t half = (int16_t)(level * (mid - 2) / 100);
    if (half < 1) half = 1;
    graphics_fill_rect(ctx, GRect(x0 + i * slot, mid - half, bar_w, half * 2), 0, GCornerNone);
  }
}

static void cancel_listen_timers(void) {
  if (s_listen_timer) { app_timer_cancel(s_listen_timer); s_listen_timer = NULL; }
  if (s_tick_timer) { app_timer_cancel(s_tick_timer); s_tick_timer = NULL; }
  if (s_wave_layer) layer_mark_dirty(s_wave_layer);
}

static void show_listening(void) {
  static char buf[200];
  snprintf(buf, sizeof(buf), "%s\n\nListening  %d:%02d\n%s\n\n%s: done\nBack: cancel",
           kind_name(s_stream_kind), s_listen_seconds / 60, s_listen_seconds % 60, kind_hint(s_stream_kind),
           touch_ready() ? "Tap or Select" : "Select");
  show_reply(buf);
}

static void listen_tick(void *ctx) {
  s_tick_timer = NULL;
  if (s_listen != LISTEN_STREAMING) return;
  s_listen_seconds++;
  show_listening();
  s_tick_timer = app_timer_register(1000, listen_tick, NULL);
}

// ---- dictation (watches or phones without the mic stream)

static void dictation_cb(DictationSession *session, DictationSessionStatus status, char *text, void *ctx) {
  if (status != DictationSessionStatusSuccess || !text || !text[0]) {
    if (window_stack_contains_window(s_reply_window)) {
      show_reply("Didn't catch that.\n\nPress Select to try again.");
    }
    return;
  }
  static char shown[DICT_BUF + 8];
  snprintf(shown, sizeof(shown), "\"%s\"", text);
  ask_text(shown, -1, s_dict_kind, text);
}

static void start_dictation(VoiceKind kind) {
  if (!s_dictation) {
    show_reply("Voice isn't available here. This watch needs a microphone and the phone connected.");
    return;
  }
  s_dict_kind = kind;
  dictation_session_enable_confirmation(s_dictation, false);
  dictation_session_start(s_dictation);
}

// ---- mic stream

static void finish_stream(void) {
  cancel_listen_timers();
  mic_stream_stop();
  s_listen = LISTEN_IDLE;
  vibes_double_pulse();
  show_reply(s_stream_kind == KIND_JOURNAL ? "Writing it down...\n\nThen it goes in your journal." : "Writing it down...");
  static char secs[12];
  snprintf(secs, sizeof(secs), "%d", s_listen_seconds);
  if (send_cmd(CMD_STREAM_END, -1, s_stream_kind, secs)) expect_reply();
  else phone_unreachable();
}

static void cancel_stream(void) {
  cancel_listen_timers();
  mic_stream_stop();
  s_listen = LISTEN_IDLE;
  send_cmd(CMD_STREAM_CANCEL, -1, s_stream_kind, NULL);
}

static void voice_fallback(VoiceKind kind) { start_dictation(kind); }

static void stream_started(void *ctx) {
  if (s_listen != LISTEN_ASKING) return;
  snprintf(s_voice_status, sizeof(s_voice_status), "Mic stream worked");
  cancel_listen_timers();
  s_listen = LISTEN_STREAMING;
  s_listen_seconds = 0;
  wave_reset();
  vibes_short_pulse();  // the "talk now" cue
  show_listening();
  s_tick_timer = app_timer_register(1000, listen_tick, NULL);
}

static void stream_stopped(MicStop reason, void *ctx) {
  if (s_listen == LISTEN_ASKING) {
    snprintf(s_voice_status, sizeof(s_voice_status),
             "Phone refused the mic (reason %d). Check Plugins preview and mic permission.", (int)reason);
    cancel_listen_timers();
    s_listen = LISTEN_IDLE;
    s_stream_refused = true;
    voice_fallback(s_stream_kind);
    return;
  }
  if (s_listen == LISTEN_STREAMING) {
    // Interrupted (notification, phone dropped): keep what was recorded.
    s_listen = LISTEN_IDLE;
    cancel_listen_timers();
    show_reply("Mic stopped. Using what was recorded...");
    static char secs[12];
    snprintf(secs, sizeof(secs), "%d", s_listen_seconds);
    if (send_cmd(CMD_STREAM_END, -1, s_stream_kind, secs)) expect_reply();
    else phone_unreachable();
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

// Every voice action starts here.
static void start_voice(VoiceKind kind) {
  if (s_listen != LISTEN_IDLE) return;
  if (!mic_stream_available()) {
    snprintf(s_voice_status, sizeof(s_voice_status), "Watch firmware has no mic stream");
  } else if (!s_phone_stream_known) {
    snprintf(s_voice_status, sizeof(s_voice_status), "Phone app never said whether it can stream");
  } else if (!s_phone_can_stream) {
    snprintf(s_voice_status, sizeof(s_voice_status), "Phone app can't stream (needs 1.16.0.1+)");
  } else if (!s_stream_refused) {
    if (!send_cmd(CMD_STREAM_BEGIN, -1, kind, NULL)) { phone_unreachable(); return; }
    MicStart r = mic_stream_start(stream_started, stream_stopped, NULL);
    if (r == MicStartOk) {
      s_stream_kind = kind;
      s_listen = LISTEN_ASKING;
      static char buf[64];
      snprintf(buf, sizeof(buf), "%s\n\nStarting the mic...", kind_name(kind));
      show_reply(buf);
      s_listen_timer = app_timer_register(STREAM_ANSWER_TIMEOUT_MS, stream_no_answer, NULL);
      return;
    }
    snprintf(s_voice_status, sizeof(s_voice_status), "Mic start failed (code %d)", (int)r);
  }
  voice_fallback(kind);
}

// ---------------------------------------------------------------- reply window

static void reply_select(ClickRecognizerRef r, void *ctx) {
  if (s_listen == LISTEN_STREAMING) { finish_stream(); return; }
  if (s_listen == LISTEN_IDLE && !s_waiting) start_voice(KIND_ASK);   // follow-up
}

static void reply_back(ClickRecognizerRef r, void *ctx) {
  if (s_listen != LISTEN_IDLE) cancel_stream();
  window_stack_pop(true);
}

static void reply_tap(GPoint p) { reply_select(NULL, NULL); }

static void reply_drag(int16_t dy) {
  if (!s_scroll) return;
  GPoint off = scroll_layer_get_content_offset(s_scroll);
  off.y += dy;
  scroll_layer_set_content_offset(s_scroll, off, false);
}

static void reply_swipe_back(void) { reply_back(NULL, NULL); }

static void reply_appear(Window *w) { touch_on(reply_tap, reply_drag, reply_swipe_back); }

static void reply_clicks(void *ctx) {
  window_single_click_subscribe(BUTTON_ID_SELECT, reply_select);
  window_single_click_subscribe(BUTTON_ID_BACK, reply_back);
}

static void reply_load(Window *w) {
  Layer *root = window_get_root_layer(w);
  GRect b = layer_get_bounds(root);
  s_scroll = scroll_layer_create(b);
  scroll_layer_set_click_config_onto_window(s_scroll, w);
  scroll_layer_set_callbacks(s_scroll, (ScrollLayerCallbacks) { .click_config_provider = reply_clicks });
  s_text = text_layer_create(GRect(0, 0, b.size.w, 4000));
  text_layer_set_font(s_text, fonts_get_system_font(FONT_KEY_GOTHIC_24_BOLD));
  text_layer_set_overflow_mode(s_text, GTextOverflowModeWordWrap);
  text_layer_set_background_color(s_text, GColorClear);
  scroll_layer_add_child(s_scroll, text_layer_get_layer(s_text));
  layer_add_child(root, scroll_layer_get_layer(s_scroll));
  s_wave_layer = layer_create(GRect(0, b.size.h - WAVE_HEIGHT - 4, b.size.w, WAVE_HEIGHT));
  layer_set_update_proc(s_wave_layer, wave_update);
  layer_add_child(root, s_wave_layer);
  layout_reply();
}

static void reply_unload(Window *w) {
  if (s_listen != LISTEN_IDLE) cancel_stream();
  layer_destroy(s_wave_layer);
  s_wave_layer = NULL;
  text_layer_destroy(s_text);
  s_text = NULL;
  scroll_layer_destroy(s_scroll);
  s_scroll = NULL;
}

// ---------------------------------------------------------------- messages from the phone

static void timer_message(DictionaryIterator *it, int32_t op) {
  Tuple *t;
  char heard[160] = "", name[TIMER_NAME_LEN] = "", msg[256], len[20];
  if ((t = dict_find(it, MESSAGE_KEY_Heard))) snprintf(heard, sizeof(heard), "\"%s\"\n\n", t->value->cstring);
  if ((t = dict_find(it, MESSAGE_KEY_TimerName))) copy_str(name, t->value->cstring, sizeof(name));
  if (op == TOP_START) {
    t = dict_find(it, MESSAGE_KEY_TimerSecs);
    int32_t secs = t ? t->value->int32 : 0;
    fmt_len(len, sizeof(len), secs);
    if (timer_add(secs, name)) {
      snprintf(msg, sizeof(msg), "%sTimer set: %s, %s.\n\nYour watch buzzes when it ends.",
               heard, name[0] ? name : "Timer", len);
    } else if (secs <= 0) {
      snprintf(msg, sizeof(msg), "%sHow long should the timer be?", heard);
    } else {
      snprintf(msg, sizeof(msg), "%sThere are already %d timers. Cancel one first.", heard, MAX_TIMERS);
    }
  } else if (op == TOP_CANCEL) {
    char which[40];
    if (timer_cancel(name, which, sizeof(which))) {
      snprintf(msg, sizeof(msg), "%sCancelled %s%s.", heard, which,
               strncmp(which, "all ", 4) == 0 || contains_ci(which, "timer") ? "" : " timer");
    } else {
      snprintf(msg, sizeof(msg), "%sNo timer%s%s running.", heard, name[0] ? " called " : "", name);
    }
  } else {
    size_t n = strlen(heard);
    copy_str(msg, heard, sizeof(msg));
    if (!s_ntimers) snprintf(msg + n, sizeof(msg) - n, "No timers running.");
    for (int i = 0; i < s_ntimers && n < sizeof(msg) - 1; i++) {
      char left[16];
      fmt_left(left, sizeof(left), s_timers[i].end - (int32_t)time(NULL));
      snprintf(msg + n, sizeof(msg) - n, "%s%s: %s left", i ? "\n" : "", s_timers[i].name, left);
      n = strlen(msg);
    }
  }
  reply_done();
  show_reply(msg);
  vibes_short_pulse();
}

static void inbox_received(DictionaryIterator *it, void *ctx) {
  Tuple *t;

  if ((t = dict_find(it, MESSAGE_KEY_Stream))) {
    s_phone_can_stream = t->value->int32 != 0;
    s_phone_stream_known = true;
  }
  if ((t = dict_find(it, MESSAGE_KEY_Levels)) && s_listen == LISTEN_STREAMING) {
    for (uint16_t i = 0; i < t->length; i++) wave_push(t->value->data[i]);
    if (s_wave_layer) layer_mark_dirty(s_wave_layer);
  }

  bool card = false;
  if ((t = dict_find(it, MESSAGE_KEY_Title))) { copy_str(s_card.title, t->value->cstring, sizeof(s_card.title)); card = true; }
  if ((t = dict_find(it, MESSAGE_KEY_Facts))) { copy_str(s_card.facts, t->value->cstring, sizeof(s_card.facts)); card = true; }
  if ((t = dict_find(it, MESSAGE_KEY_Sub))) { copy_str(s_card.sub, t->value->cstring, sizeof(s_card.sub)); card = true; }
  if ((t = dict_find(it, MESSAGE_KEY_Theme))) { s_card.theme = t->value->int32; card = true; }
  if ((t = dict_find(it, MESSAGE_KEY_Actions))) {
    copy_str(s_actions_raw, t->value->cstring, sizeof(s_actions_raw));
    parse_actions(s_actions_raw);
    card = true;
  }
  if (card) {
    save_card();
    apply_highlight();
    reload_menus();
  }

  if ((t = dict_find(it, MESSAGE_KEY_TimerOp))) timer_message(it, t->value->int32);

  if ((t = dict_find(it, MESSAGE_KEY_Status))) {
    if (s_waiting && s_listen == LISTEN_IDLE) {
      show_reply(t->value->cstring);   // progress, no buzz
      expect_reply();
    } else if (s_listen == LISTEN_IDLE) {
      toast(t->value->cstring);
    }
  }

  if ((t = dict_find(it, MESSAGE_KEY_Text))) {
    Tuple *part = dict_find(it, MESSAGE_KEY_Part);
    Tuple *fin = dict_find(it, MESSAGE_KEY_Final);
    int32_t p = part ? part->value->int32 : 0;
    bool last = fin ? fin->value->int32 != 0 : true;
    static char assembling[REPLY_BUF];
    if (p == 0) assembling[0] = '\0';
    size_t n = strlen(assembling);
    copy_str(assembling + n, t->value->cstring, sizeof(assembling) - n);
    if (last && s_listen == LISTEN_IDLE) {
      bool wanted = s_waiting || window_stack_contains_window(s_reply_window);
      reply_done();
      if (wanted) {
        show_reply(assembling);
        vibes_short_pulse();
      }
    }
  }
}

static void outbox_failed(DictionaryIterator *it, AppMessageResult reason, void *ctx) {
  if (s_listen != LISTEN_IDLE) return;
  if (s_waiting) phone_unreachable();
  else toast("Couldn't reach your phone");
}

// ---------------------------------------------------------------- clock

static void tick_handler(struct tm *t, TimeUnits changed) {
  if (s_ntimers && s_timers[0].end <= (int32_t)time(NULL)) fire_due();
  if (s_main_menu) layer_mark_dirty(menu_layer_get_layer(s_main_menu));
  if (s_timers_menu) layer_mark_dirty(menu_layer_get_layer(s_timers_menu));
}

// ---------------------------------------------------------------- app

static Window *make_window(WindowHandlers h, ClickConfigProvider clicks) {
  Window *w = window_create();
  window_set_window_handlers(w, h);
  if (clicks) window_set_click_config_provider(w, clicks);
  return w;
}

static void init(void) {
  load_card();
  load_timers();

#if defined(PBL_TOUCH)
  app_touch_navigation_enable(true);   // taps and swipes work in the menus
#endif
  s_main_window = make_window((WindowHandlers) { .load = main_load, .appear = menu_appear,
                                                 .unload = main_unload }, NULL);
  s_reply_window = make_window((WindowHandlers) { .load = reply_load, .appear = reply_appear,
                                                  .unload = reply_unload }, NULL);
  s_create_window = make_window((WindowHandlers) { .load = create_load, .appear = menu_appear,
                                                   .unload = create_unload }, NULL);
  s_timers_window = make_window((WindowHandlers) { .load = timers_load, .appear = menu_appear,
                                                   .unload = timers_unload }, NULL);
  s_picker_window = make_window((WindowHandlers) { .load = picker_load, .appear = picker_appear,
                                                   .unload = picker_unload }, picker_clicks);
  s_alert_window = make_window((WindowHandlers) { .load = alert_load, .appear = alert_appear,
                                                  .unload = alert_unload }, alert_clicks);
#if defined(PBL_TOUCH)
  // These read the touchscreen themselves.
  window_set_touch_bridge_disabled(s_reply_window, true);
  window_set_touch_bridge_disabled(s_picker_window, true);
  window_set_touch_bridge_disabled(s_alert_window, true);
#endif

  s_dictation = dictation_session_create(DICT_BUF, dictation_cb, NULL);

  app_message_register_inbox_received(inbox_received);
  app_message_register_outbox_failed(outbox_failed);
  uint32_t in = app_message_inbox_size_maximum();
  if (in > 2048) in = 2048;
  uint32_t out = app_message_outbox_size_maximum();
  if (out > DICT_BUF + 128) out = DICT_BUF + 128;
  app_message_open(in, out);

  wakeup_service_subscribe(wakeup_handler);
  s_second_ticks = !(s_ntimers > 0);  // differs from what's wanted, so update_ticks subscribes
  update_ticks();

  window_stack_push(s_main_window, false);
  fire_due();                       // ended while the app was closed (or this is the wakeup launch)
}

static void deinit(void) {
  if (s_listen != LISTEN_IDLE) mic_stream_stop();
  if (s_dictation) dictation_session_destroy(s_dictation);
  tick_timer_service_unsubscribe();
  touch_off();
  window_destroy(s_alert_window);
  window_destroy(s_picker_window);
  window_destroy(s_timers_window);
  window_destroy(s_create_window);
  window_destroy(s_reply_window);
  window_destroy(s_main_window);
}

int main(void) {
  init();
  app_event_loop();
  deinit();
}
