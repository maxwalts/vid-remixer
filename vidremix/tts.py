"""Outro narration via the ElevenLabs text-to-speech API."""

from pathlib import Path

import httpx

from . import config

_API_BASE = "https://api.elevenlabs.io/v1/text-to-speech"


def synthesize(text: str, out_path: Path) -> Path:
    """Synthesize `text` to an mp3 at `out_path` and return that path.

    Raises RuntimeError if no API key is configured or the request fails.
    """
    key = config.get_elevenlabs_key()
    if not key:
        raise RuntimeError("ELEVENLABS_API_KEY is not set in .env")

    resp = httpx.post(
        f"{_API_BASE}/{config.elevenlabs_voice_id()}",
        headers={
            "xi-api-key": key,
            "accept": "audio/mpeg",
            "content-type": "application/json",
        },
        json={
            "text": text,
            "model_id": config.ELEVENLABS_MODEL,
            "voice_settings": {
                "stability": 0.5,
                "similarity_boost": 0.75,
                "style": 0.6,        # 60% style exaggeration
                "speed": 1.15,       # 1.15x narration pace
            },
        },
        timeout=120.0,
    )
    if resp.status_code == 402:
        raise RuntimeError(
            "ElevenLabs rejected the voice (paid plan required). Set "
            "ELEVENLABS_VOICE_ID in .env to a default voice your plan allows."
        )
    if resp.status_code != 200:
        raise RuntimeError(
            f"ElevenLabs API error {resp.status_code}: {resp.text[:200]}"
        )

    out_path.write_bytes(resp.content)
    return out_path
