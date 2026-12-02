# Home Mind for Pebble

The Home Mind card for right now (time of day, where you are) with what you can do under it, plus
voice and timers.

## Voice
Talk (or hold Select anywhere on the card) streams the watch mic to the phone (Pebble Time 2,
firmware 4.43+, Core Pebble app 1.16.0.1+ with Plugins preview on and the mic allowed). Home
Assistant's own speech-to-text writes it down — `stt.faster_whisper` by default, which runs on your
Home Assistant — and it goes to `conversation.home_mind`. A level wave shows it hearing you,
Select = done, Back = cancel, and there's no length limit (long recordings go in 45 s pieces).
If the stream isn't available, system dictation is used instead.

The audio goes through the `pebble_stt` bridge in Home Assistant when it's installed (needed on
iPhone, see ../ha-claude), otherwise through `/api/stt/<entity>`.

## Create
- **Think about it**: for something hard. Home Mind says "let me get back to you", a bigger model works on it,
  and the answer arrives as a phone notification (which the Pebble shows). A plain Talk does the same for questions
  it judges hard (why, compare, plan...).
- **Timer** (pick minutes) or **Timer by voice** ("pasta, 12 minutes"). Timers run on the watch:
  the soonest one counts down at the bottom of the card, and your wrist buzzes when it ends, even
  with the app closed. Down on the alert = 1 more minute. **Timers** lists them; Select cancels.
- Saying "set a 10 minute timer", "cancel the pasta timer", "how long is left on my timer" or
  "remind me in 20 minutes to check the oven" in a normal Talk also makes a watch timer.
- **Reminder**, **Calendar event**, **Remember**, **Idea** go to Home Mind, worded so its own
  commands handle them ("Remind me to …", "Schedule …", "Remember: …", "Idea: …").
- **Journal** is saved word for word to `calendar.mind_journal`.

## Touch (Pebble Time 2)
Menus scroll and open by tap and swipe (the system's touch navigation). On the answer screen,
drag to scroll, tap to talk again (or tap to finish while it's listening), and swipe right to go
back. In the timer picker, tap + or -, and tap the number to start. On a timer alert, tap anywhere
to stop it, or tap +1 minute. A brush against a sleeping screen is ignored except on the alert.
Turn touch off in the watch's Settings → Display → Touch and everything works by buttons as before.

## Files
- `src/c/main.c` watch UI; `src/c/mic_stream.*` mic stream shim
- `src/pkjs/index.js` phone side; `voice.js` what to do with what you said; `config.js` settings page
