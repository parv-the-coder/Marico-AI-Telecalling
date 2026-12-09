"""Speech services: Sarvam AI speech-to-text (saaras:v4) and text-to-speech (bulbul).

API details follow docs.sarvam.ai (read 2026-12-07):
  STT  POST https://api.sarvam.ai/speech-to-text   multipart: file, model, mode, language_code
       -> {"transcript", "language_code", "language_probability"}; REST max 30 s audio
  TTS  POST https://api.sarvam.ai/text-to-speech   json: text (<= 2500 chars), language_code,
       speaker, model, pace, speech_sample_rate, output_audio_codec
       -> {"audios": [base64 wav]}
  Auth header: api-subscription-key

Voices (measured 2026-12-07, same Hindi sentence): bulbul:v4-flash ~1.1 s, bulbul:v3 ~2.5 s.
v4-flash has persona voices but no female Tamil one, so Tamil stays on v3 'kavitha' to
keep Meera's voice consistent. Override in .env as "model/speaker", e.g.
SARVAM_VOICE_HINDI=bulbul:v4-flash/ritu_hi_sales. Also SARVAM_STT_MODEL, SARVAM_STT_MODE,
SARVAM_TTS_PACE.
"""
from __future__ import annotations

import base64
import os
import time
from dataclasses import dataclass

import httpx

from .. import config
from ..llm import load_env

STT_URL = "https://api.sarvam.ai/speech-to-text"
TTS_URL = "https://api.sarvam.ai/text-to-speech"


class SpeechError(RuntimeError):
    pass


@dataclass
class Transcript:
    text: str
    language_code: str | None
    probability: float | None
    latency_s: float


def language_of(code: str | None) -> str | None:
    """'hi-IN' -> 'Hindi' for the languages the agent speaks."""
    for name, c in config.SUPPORTED_LANGUAGES.items():
        if code and code.lower().startswith(c.split("-")[0]):
            return name
    return None


class SarvamSpeech:
    def __init__(self, api_key: str | None = None, timeout: float = 20.0):
        load_env()
        self.key = api_key or os.environ.get("SARVAM_API_KEY", "")
        if not self.key:
            raise SpeechError("SARVAM_API_KEY is not set (put it in .env)")
        self.client = httpx.Client(timeout=timeout, headers={"api-subscription-key": self.key})
        self.stt_model = os.environ.get("SARVAM_STT_MODEL", "saaras:v4")
        self.stt_mode = os.environ.get("SARVAM_STT_MODE", "transcribe")
        self.pace = float(os.environ.get("SARVAM_TTS_PACE", "1.05"))
        defaults = {"Hindi": "bulbul:v4-flash/simran_enhi_customer",
                    "English": "bulbul:v4-flash/simran_en_customer",
                    "Tamil": "bulbul:v3/kavitha"}
        self.voices = {lang: tuple(os.environ.get(f"SARVAM_VOICE_{lang.upper()}", v).split("/", 1))
                       for lang, v in defaults.items()}

    def _check(self, r: httpx.Response, what: str) -> dict:
        if r.status_code != 200:
            raise SpeechError(f"Sarvam {what} HTTP {r.status_code}: {r.text[:300]}")
        return r.json()

    def transcribe(self, wav: bytes, language: str | None = None) -> Transcript:
        """Speech to text. Auto-detects the language; if it detects one the agent
        doesn't speak, retries with the call's current language."""
        t0 = time.time()
        res = self._stt(wav, "unknown")
        if language and res.get("transcript") and language_of(res.get("language_code")) is None:
            res = self._stt(wav, config.SUPPORTED_LANGUAGES[language])
        return Transcript((res.get("transcript") or "").strip(), res.get("language_code"),
                          res.get("language_probability"), time.time() - t0)

    def _stt(self, wav: bytes, language_code: str) -> dict:
        r = self.client.post(STT_URL, files={"file": ("speech.wav", wav, "audio/wav")},
                             data={"model": self.stt_model, "mode": self.stt_mode,
                                   "language_code": language_code})
        return self._check(r, "speech-to-text")

    def synthesize(self, text: str, language: str) -> bytes:
        """Text to speech; returns WAV bytes (22.05 kHz)."""
        text = text.strip()[:2500]
        if not text:
            return b""
        model, speaker = self.voices.get(language, self.voices["English"])
        r = self.client.post(TTS_URL, json={
            "text": text,
            "language_code": config.SUPPORTED_LANGUAGES.get(language, "en-IN"),
            "speaker": speaker,
            "model": model,
            "pace": self.pace,
            "enable_preprocessing": True,     # numbers, rupee amounts, mixed script
            "speech_sample_rate": 22050,
            "output_audio_codec": "wav",
        })
        audios = self._check(r, "text-to-speech").get("audios") or []
        if not audios:
            raise SpeechError("Sarvam text-to-speech returned no audio")
        return base64.b64decode(audios[0])
