"""Project paths, defaults, and minimal .env loading."""

import os
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP_DIR = ROOT / ".tmp"
OUTPUT_DIR = ROOT / "output"

# Caption generation
DEFAULT_MODEL = "claude-opus-4-7"

# Local Whisper model used to transcribe the video for moment-finding and
# caption context. "base" balances accuracy against speed; downloaded on first
# use.
WHISPER_MODEL = "base"

# Videos longer than this (seconds) are not transcribed whole: a minimal set of
# random, non-overlapping windows of this length is sampled instead, so only a
# slice of a long video is ever transcribed and sent on to Claude.
INPUT_WINDOW_SECONDS = 300

# ElevenLabs text-to-speech: the outro narration spoken by the stick figure.
# "Liam" is a default voice (a young, articulate social-media creator delivery)
# usable on free plans; "library" voices require a paid plan. Override the
# voice with ELEVENLABS_VOICE_ID.
ELEVENLABS_MODEL = "eleven_multilingual_v2"
DEFAULT_VOICE_ID = "TX3LPaxmHKxFdv7VOQHJ"  # ElevenLabs default voice "Liam"

# Render
WIDTH = 1080
HEIGHT = 1920
FPS = 30
CAPTION_Y = 230          # top safe-zone offset for the hook caption
LOGO_HEIGHT = 96         # sponsor logo height in px
LOGO_BOTTOM_MARGIN = 130

# Source clip length, in seconds. Kept short so clip + outro stays under ~20s
# total — short videos loop and replay, which lifts completion and watch-time.
MIN_CLIP_SECONDS = 6
MAX_CLIP_SECONDS = 11

# Outro card: duration is derived from the commentary's word count so the
# text stays on screen long enough to read, then clamped to this range.
# The commentary is intentionally a single short thought, spoken in 5-8s, so
# the outro stays under ~9s and the whole clip stays under ~20s.
OUTRO_WORDS_PER_SECOND = 2.5   # comfortable on-screen reading pace (~150 wpm)
OUTRO_PADDING_SECONDS = 1.5    # extra time to begin and finish reading
OUTRO_MIN_SECONDS = 5
OUTRO_MAX_SECONDS = 9
# When narrated, the outro holds its final, fully-revealed card for this long
# after the speech ends — a clean held frame so the loop point reads cleanly.
OUTRO_HOLD_SECONDS = 1

# When narrated, the commentary is revealed a few words at a time in sync with
# the speech rather than shown all at once.
OUTRO_REVEAL_MAX_WORDS = 3     # words shown on screen at a time
OUTRO_REVEAL_FONT_SIZE = 104   # larger type, since only a few words are shown

# Outro card: rasterized width of the talking-head character, which sits on a
# light panel anchored in the bottom-right corner of the frame.
OUTRO_FIGURE_WIDTH = int(WIDTH * 0.80)


DEFAULT_CLIP_COUNT = 1   # clips cut from different parts of each source video


def random_clip_seconds() -> float:
    """Pick a random source-clip length within [MIN, MAX]_CLIP_SECONDS."""
    return round(random.uniform(MIN_CLIP_SECONDS, MAX_CLIP_SECONDS), 1)


def plan_segments(duration: float, count: int = DEFAULT_CLIP_COUNT,
                  length: float | None = None) -> list[tuple[float, float]]:
    """Pick `count` (start, length) clip windows from spread-out parts.

    The video is split into `count` equal spans and one randomly placed
    window is taken from each, so the clips come from different parts. When
    `length` is None each clip gets a random 7-15s length; otherwise every
    clip uses that fixed length. Windows are clamped to stay inside the video.
    """
    segments: list[tuple[float, float]] = []
    for k in range(count):
        clip_len = length if length is not None else random_clip_seconds()
        if duration <= 0:
            # duration unknown: fall back to clips from the start
            segments.append((0.0, round(clip_len, 1)))
            continue
        lo = duration * k / count
        hi = duration * (k + 1) / count
        clip_len = min(clip_len, hi - lo)          # keep the window in its span
        start = random.uniform(lo, hi - clip_len)
        segments.append((round(start, 1), round(clip_len, 1)))
    return segments


def outro_seconds_for(text: str) -> int:
    """Reading time for `text` on the outro card, clamped to a sane range."""
    words = len(text.split())
    seconds = words / OUTRO_WORDS_PER_SECOND + OUTRO_PADDING_SECONDS
    return int(max(OUTRO_MIN_SECONDS, min(OUTRO_MAX_SECONDS, round(seconds))))

# Fonts. Roboto Bold is bundled in assets/ so every clip uses the same
# typeface regardless of host machine; override with --font.
ASSETS_DIR = Path(__file__).resolve().parent / "assets"
DEFAULT_FONT = str(ASSETS_DIR / "Roboto-Bold.ttf")
FALLBACK_FONT = "/System/Library/Fonts/Helvetica.ttc"

_ENV_LOADED = False


def load_env():
    """Load KEY=VALUE pairs from .env into os.environ (without overriding)."""
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    _ENV_LOADED = True
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


def get_api_key() -> str:
    load_env()
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY is not set. Copy .env.example to .env and add your key."
        )
    return key


def get_elevenlabs_key() -> str | None:
    """Return the ElevenLabs API key, or None if narration is not configured."""
    load_env()
    return os.environ.get("ELEVENLABS_API_KEY") or None


def elevenlabs_voice_id() -> str:
    """Return the ElevenLabs voice id (override via ELEVENLABS_VOICE_ID)."""
    load_env()
    return os.environ.get("ELEVENLABS_VOICE_ID") or DEFAULT_VOICE_ID


def resolve_font(path: str | None) -> str:
    """Return a usable font path, falling back if the requested one is missing."""
    for candidate in (path, DEFAULT_FONT, FALLBACK_FONT):
        if candidate and Path(candidate).exists():
            return candidate
    raise RuntimeError(
        "No usable font found. Pass --font with a path to a .ttf/.ttc file."
    )
