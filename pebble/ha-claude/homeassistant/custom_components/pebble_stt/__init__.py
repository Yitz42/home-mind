"""Pebble STT bridge.

Accepts watch-mic audio as base64 text in JSON (which the iPhone Pebble app
can upload reliably, unlike raw binary bodies) and runs it through a Home
Assistant speech-to-text entity.

POST /api/pebble_stt   (Bearer token required)
  {"audio": "<base64 16 kHz 16-bit mono PCM>", "entity_id": "stt.home_assistant_cloud",
   "language": "en-US"}
-> {"text": "...", "result": "success" | "error", "received_bytes": N, "level_dbfs": -23.5}
"""
from __future__ import annotations

import base64
import binascii
import logging
import math
import os
import re
import struct
from datetime import datetime

from homeassistant.components import stt
from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

_LOGGER = logging.getLogger(__name__)
DOMAIN = "pebble_stt"
CONFIG_SCHEMA = cv.empty_config_schema(DOMAIN)
CHUNK = 4096
KEEP_RECORDINGS = 100          # newest WAVs kept; older ones are deleted
RECORDINGS_SUBDIR = "pebble_recordings"


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    hass.http.register_view(PebbleSttView())
    return True


def _wav_header(data_len: int) -> bytes:
    """44-byte RIFF/WAVE header for 16 kHz, 16-bit, mono PCM."""
    return (
        b"RIFF" + struct.pack("<I", 36 + data_len) + b"WAVE"
        + b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, 16000, 32000, 2, 16)
        + b"data" + struct.pack("<I", data_len)
    )


def _recordings_dir(hass: HomeAssistant) -> str:
    media = (hass.config.media_dirs or {}).get("local") or "/media"
    return os.path.join(media, RECORDINGS_SUBDIR)


def _save_recording(folder: str, name: str, wav: bytes, transcript: str) -> str:
    """Write <name>.wav and <name>.txt, then prune old recordings."""
    os.makedirs(folder, exist_ok=True)
    base = os.path.join(folder, name)
    with open(base + ".wav", "wb") as f:
        f.write(wav)
    with open(base + ".txt", "w", encoding="utf-8") as f:
        f.write(transcript or "")
    wavs = sorted(n for n in os.listdir(folder) if n.endswith(".wav"))
    for old in wavs[:-KEEP_RECORDINGS]:
        for ext in (".wav", ".txt"):
            try:
                os.remove(os.path.join(folder, old[:-4] + ext))
            except OSError:
                pass
    return name + ".wav"


def _level_dbfs(pcm: bytes) -> float | None:
    n = len(pcm) // 2
    if not n:
        return None
    step = max(1, n // 20000)  # sample at most ~20k values
    total = 0
    count = 0
    for (v,) in struct.iter_unpack("<h", pcm[: n * 2]):
        if count % step == 0:
            total += v * v
        count += 1
    rms = math.sqrt(total / max(1, count // step))
    return round(20 * math.log10(rms / 32768), 1) if rms >= 1 else -120.0


class PebbleSttView(HomeAssistantView):
    url = "/api/pebble_stt"
    name = "api:pebble_stt"
    requires_auth = True

    async def post(self, request):
        hass = request.app[KEY_HASS]
        try:
            body = await request.json()
            pcm = base64.b64decode(body.get("audio", ""), validate=True)
        except (ValueError, binascii.Error) as err:
            return self.json({"text": None, "result": "error", "detail": f"bad request: {err}"}, 400)

        # Drop a WAV header if one was sent.
        if pcm[:4] == b"RIFF" and len(pcm) > 44:
            pcm = pcm[44:]

        entity_id = body.get("entity_id", "stt.home_assistant_cloud")
        language = body.get("language", "en-US")
        entity = stt.async_get_speech_to_text_entity(hass, entity_id)
        if entity is None:
            return self.json({"text": None, "result": "error",
                              "detail": f"no stt entity {entity_id}"}, 404)

        metadata = stt.SpeechMetadata(
            language=language,
            format=stt.AudioFormats.WAV,
            codec=stt.AudioCodecs.PCM,
            bit_rate=stt.AudioBitRates.BITRATE_16,
            sample_rate=stt.AudioSampleRates.SAMPLERATE_16000,
            channel=stt.AudioChannels.CHANNEL_MONO,
        )
        if not entity.check_metadata(metadata):
            return self.json({"text": None, "result": "error",
                              "detail": f"{entity_id} does not support {language} 16k PCM"}, 415)

        def audio_stream(data: bytes):
            async def gen():
                for i in range(0, len(data), CHUNK):
                    yield data[i : i + CHUNK]
            return gen()

        level = await hass.async_add_executor_job(_level_dbfs, pcm)

        # Home Assistant Cloud wants a real WAV file; local engines like Whisper
        # want raw PCM. Try WAV first, then raw if that comes back empty.
        attempts = [("wav", _wav_header(len(pcm)) + pcm), ("raw", pcm)]
        result = None
        mode = None
        errors = []
        for mode, data in attempts:
            try:
                result = await entity.internal_async_process_audio_stream(metadata, audio_stream(data))
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Pebble STT (%s) failed: %s", mode, err)
                errors.append(f"{mode}: {err}")
                continue
            _LOGGER.debug("Pebble STT (%s): %s bytes, %s dBFS -> %s", mode, len(pcm), level, result)
            if result.text:
                break

        # Keep a copy so the wearer can listen to what was actually captured.
        saved = None
        if body.get("save", True):
            raw_name = str(body.get("name") or datetime.now().strftime("%Y%m%d-%H%M%S"))
            name = re.sub(r"[^A-Za-z0-9_.-]", "_", raw_name)[:80]
            try:
                saved = await hass.async_add_executor_job(
                    _save_recording, _recordings_dir(hass), name,
                    _wav_header(len(pcm)) + pcm, result.text if result else "")
            except OSError as err:
                _LOGGER.warning("Pebble STT: could not save recording: %s", err)

        state = None
        if result is not None:
            state = result.result.value if hasattr(result.result, "value") else str(result.result)
        return self.json({
            "text": result.text if result else None,
            "result": state or "error",
            "mode": mode,
            "detail": "; ".join(errors) or (None if (result and result.text) else "empty transcript"),
            "received_bytes": len(pcm),
            "level_dbfs": level,
            "saved": saved,
        })
