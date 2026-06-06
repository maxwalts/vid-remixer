"""Transcribe a source video's audio with a local Whisper model.

The transcript drives moment selection (`caption.find_moments`) and the
captions. It is produced locally with faster-whisper — no API, no network — so
it reflects exactly what is said. Long videos are kept cheap upstream: only
sampled windows of them are ever downloaded (see `download.download`), so the
file handed here is already short.
"""

from pathlib import Path

from faster_whisper import WhisperModel

from . import config

_model: WhisperModel | None = None


def _get_model() -> WhisperModel:
    """Load the Whisper model once and reuse it across the run."""
    global _model
    if _model is None:
        _model = WhisperModel(config.WHISPER_MODEL, device="cpu",
                              compute_type="int8")
    return _model


def transcribe_video(video_path: Path) -> list[tuple[float, str]]:
    """Transcribe the video, returning timed cues on its own timeline.

    Each cue is (start_seconds, text), in chronological order. Raises on model
    failure; callers fall back gracefully.
    """
    segments, _ = _get_model().transcribe(str(video_path), vad_filter=True)
    cues: list[tuple[float, str]] = []
    for seg in segments:
        text = seg.text.strip()
        if text:
            cues.append((seg.start, text))
    return sorted(cues)
