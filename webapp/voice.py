"""Voice service — JARVIS-style spoken conversation with the CEO agent (item 4).

Two complementary paths, both served from the SAME origin (the FastAPI app) so
the browser needs no third-party SDK and no cross-origin media setup:

  SPEAK (TTS): text -> MP3 audio, synthesised locally by edge-tts (Microsoft
               Edge neural voices). The default voice, en-GB-RyanNeural, is a
               calm, capable, slightly-British male voice — the JARVIS feel the
               user asked for. No cloud key, free, works offline-from-a-key.
               Voice is configurable per request, falling back to a sensible
               default.

  HEAR (STT):  audio blob -> text. Primary capture is the browser's Web Speech
               API (SpeechRecognition) which needs no round-trip; the server
               path transcribes a recorded blob via an OpenAI-compatible
               gateway /v1/audio/transcriptions endpoint when the gateway
               exposes one. If neither is available, a clean error is returned
               rather than a crash.

Design: voice is a THIN wrapper so the CEO's tool-calling loop is unchanged —
the UI transcribes the user's speech, feeds the text to the existing
/api/ceo/chat endpoint, then speaks the reply back through /api/voice/speak.
Degradation is graceful everywhere; a missing dependency never breaks the rest
of the platform.
"""

from __future__ import annotations

import io

from fastapi import UploadFile

# ---------------------------------------------------------------------------
# TTS (text -> speech). edge-tts is optional; if it is not installed, speak()
# returns a clean error instead of crashing the import.
# ---------------------------------------------------------------------------

# Natural, warm, conversational defaults — the CEO should sound like a human
# colleague, not a screen-reader. Jenny is a warm US female; Sonia a calm UK
# female; Christopher a relaxed US male. The rate/pitch tweaks below make the
# read feel like speech, not dictation.
DEFAULT_VOICE = "en-US-JennyNeural"
DEFAULT_RATE = "-8%"       # slightly slower than default = calmer, more human
DEFAULT_PITCH = "+0Hz"

# Common streaming/neural voices that read like a real person.
SUPPORTED_VOICES = [
    "en-US-JennyNeural",    # default — warm, friendly, natural
    "en-GB-SoniaNeural",    # calm British female
    "en-US-ChristopherNeural",  # relaxed US male
    "en-US-MichelleNeural", # warm US female
    "en-US-AriaNeural",     # bright, energetic
    "en-GB-RyanNeural",     # capable British male
    "en-US-GuyNeural",      # steady US male
]

try:
    import edge_tts  # type: ignore
    _EDGE_OK = True
except Exception:  # pragma: no cover - only when edge-tts is absent
    edge_tts = None  # type: ignore
    _EDGE_OK = False


def tts_available() -> bool:
    return _EDGE_OK


def voices() -> list[str]:
    return SUPPORTED_VOICES


async def speak(text: str, voice: str = DEFAULT_VOICE,
                rate: str = DEFAULT_RATE, pitch: str = DEFAULT_PITCH) -> bytes:
    """Synthesise `text` into MP3 bytes with the requested voice.

    `rate`/`pitch` shape the delivery so short conversational segments sound
    natural (the client speaks sentence-by-sentence with pauses).
    Raises RuntimeError if edge-tts is unavailable or the synthesis fails.
    """
    if not _EDGE_OK:
        raise RuntimeError(
            "Text-to-speech is unavailable: the optional 'edge-tts' package is "
            "not installed. pip install edge-tts to enable the CEO voice.")
    if voice not in SUPPORTED_VOICES:
        voice = DEFAULT_VOICE
    buf = io.BytesIO()
    try:
        communicate = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                buf.write(chunk["data"])
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"speech synthesis failed: {exc}") from exc
    data = buf.getvalue()
    if not data:
        raise RuntimeError("speech synthesis returned no audio")
    return data


# ---------------------------------------------------------------------------
# STT (speech -> text). Browser Web Speech is primary; a gateway transcription
# endpoint is the server-side fallback for recorded blobs.
# ---------------------------------------------------------------------------

async def transcribe_audio(file: UploadFile,
                           *, gateway_client=None) -> dict:
    """Transcribe an uploaded audio blob.

    `gateway_client` is an optional object exposing a `transcribe_audio(file)`
    coroutine that POSTs to an OpenAI-compatible /v1/audio/transcriptions
    endpoint. When absent, we return a clean not-available response so the UI
    falls back to the browser's SpeechRecognition instead of erroring blindly.
    """
    data = await file.read()
    if not data:
        return {"ok": False, "error": "empty audio", "text": ""}
    if gateway_client is not None and callable(getattr(
            gateway_client, "transcribe_audio", None)):
        try:
            text = await gateway_client.transcribe_audio(
                filename=file.filename or "audio.webm", data=data)
            if not text or not text.strip():
                return {"ok": True, "text": "", "empty": True}
            return {"ok": True, "text": text.strip()}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                    "text": ""}
    return {
        "ok": False,
        "error": "No server-side speech-to-text model is configured. Use the "
                 "browser's built-in microphone (Web Speech API) to dictate.",
        "text": "",
    }
