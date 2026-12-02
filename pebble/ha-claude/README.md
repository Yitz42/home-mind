# HA Claude — Pebble watchapp for Home Assistant

Talk to your Home Assistant Claude agent from your Pebble, save ideas by voice, and browse your Ideas lists. It uses plain HTTPS (the REST API), so it works with the iPhone Pebble app.

## Voice: mic streaming (Pebble Time 2, firmware 4.43+)
If your phone app supports it (Core Pebble app 1.16.0.1+), the app streams the watch mic to your phone, and **Home Assistant's own speech-to-text** (`stt.home_assistant_cloud`) transcribes it instead of Pebble dictation.
- The watch **buzzes when the mic is live**, and that's your cue to talk.
- A live **mic level wave** scrolls under the timer while you talk, so you can see it hearing you.
- A timer counts while you talk. **Select = done**, **Back = cancel**. Silence never ends a recording, and there's no length limit (long recordings are transcribed in 45 s pieces).
- **Phone setup:** in the Pebble app, turn on the **Plugins preview**, then allow the **microphone** for HA Claude.
- If the phone refuses or doesn't answer within 5 s, the app falls back to normal dictation until you relaunch it.

### Home Assistant side: pebble_stt bridge (needed on iPhone)
The iPhone Pebble app can't upload raw audio, so the app sends it as base64 text to a small bridge in Home Assistant, which runs the speech-to-text there.
1. Copy `homeassistant/custom_components/pebble_stt` into Home Assistant's `config/custom_components/` folder. On a Mac: Finder → Go → Connect to Server → `smb://homeassistant.local` (your Samba NAS app), then open `config`.
2. Add this line to `configuration.yaml` (File editor app): `pebble_stt:`
3. Restart Home Assistant.
Until it's installed, the app falls back to HA's built-in `/api/stt` upload.

## Watch menu
- **Ask Jeeves**: dictate anything, up to about 1,000 characters. The reply shows up on the watch, and **Select** lets you reply by voice in the same conversation.
- **Long note**: no length limit. Each time you pause, that piece is saved and listening restarts on its own. If it's silent (or you press Back), the note pauses; it never sends by itself. While paused: **Select** = keep talking, **hold Select** = send everything, **Back** = discard. Start with "idea…" if you want it filed as an idea.
- **Mind Journal**: works like Long note (talk as long as you want; silence only pauses). **Hold Select** saves the entry word for word to the Mind Journal calendar in Home Assistant, timestamped when you spoke it. Every night, a summary of the day's entries gets added.
- **Quick idea**: dictate an idea. It gets sent as `idea: …`, Claude files it in the right list, and you get a confirmation.
- **Projects / Book & Framework / Random**: shows the open items in each Ideas list.
- **New conversation**: clears the chat context.

## Build (on your Mac)
```
cd ha-claude
pebble build
```
This creates `build/ha-claude.pbw`.

## Install
- **Over Wi-Fi:** turn on Developer Connection in the Pebble phone app, then run `pebble install --phone <phone-IP>`.
- **Or:** copy the `.pbw` to your iPhone (AirDrop or Files) and open it with the Pebble app.

## Set up
1. In Home Assistant, go to Profile → Security → **Long-lived access tokens** → Create.
2. In the Pebble phone app, open **HA Claude → Settings** and paste the token. The URL and agent come pre-filled.

If the settings page doesn't open on your phone, put the token in `src/pkjs/config.js` and rebuild.

## Files
- `resources/images/menu_icon.png`: app icon (25x25, speech bubble with a waveform)
- `src/c/mic_stream.c/.h`: mic streaming shim (firmware 4.43+)
- `src/c/main.c`: watch UI (menu, dictation, scrolling reply screen)
- `src/pkjs/index.js`: phone side (HA REST calls, settings page)
- `src/pkjs/config.js`: default URL, token and agent

HA endpoints used: `POST /api/conversation/process` and `POST /api/services/todo/get_items?return_response`.
