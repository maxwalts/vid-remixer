"""Download a source video (or just sampled windows of it) via yt-dlp."""

import json
import random
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import config

_VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".mov"}
_AUDIO_EXTS = {".m4a", ".mp4", ".webm", ".opus", ".aac", ".mp3", ".ogg"}

# Extra yt-dlp args: fetch HLS/DASH fragments a few at a time instead of one
# by one. The downloaded bytes are identical; it just parallelizes the transfer.
_FRAG_ARGS = ["--concurrent-fragments", "4"]


@dataclass
class WindowPlan:
    """Maps the sampled-window timeline back to original source-video time.

    For long videos only the *audio* of a few random windows is downloaded up
    front (concatenated into one file on a 0-based "window timeline"); the clip
    video itself is fetched later, once a moment is picked. Window k occupies
    [k*length, (k+1)*length) on the window timeline and begins at `offsets[k]`
    in the original video.
    """
    url: str
    offsets: list[float]
    length: float


@dataclass
class SourceVideo:
    path: Path                       # local video (or, pre-fetch, audio) file
    title: str
    description: str
    uploader: str
    duration: float                  # length of `path` in seconds
    cues: list[tuple[float, str]]    # timed transcript cues, [] if unavailable
    plan: WindowPlan | None = None   # set when `path` is window audio only

    @property
    def has_transcript(self) -> bool:
        return bool(self.cues)

    def transcript_window(self, start: float, end: float) -> str:
        """Timestamped transcript for cues that begin within [start, end).

        Each line is "[M:SS] text" using the video's timeline, in chronological
        order, so a reader can see what is said first vs. last inside the clip.
        """
        out: list[str] = []
        seen: set[str] = set()
        for ts, text in sorted(self.cues):
            if ts < start or ts >= end:
                continue
            key = text.lower()
            if key not in seen:
                seen.add(key)
                m, s = divmod(int(ts), 60)
                out.append(f"[{m}:{s:02d}] {text}")
        return "\n".join(out)


def _run(cmd: list[str]) -> str:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(
            f"command failed ({proc.returncode}): {' '.join(cmd)}\n{proc.stderr.strip()}"
        )
    return proc.stdout


def _vtt_ts_to_seconds(ts: str) -> float:
    """Convert a WebVTT timestamp (HH:MM:SS.mmm or MM:SS.mmm) to seconds."""
    parts = [float(p) for p in ts.split(":")]
    if len(parts) == 3:
        h, m, s = parts
    elif len(parts) == 2:
        h, m, s = 0.0, parts[0], parts[1]
    else:
        return 0.0
    return h * 3600 + m * 60 + s


def _parse_vtt_cues(vtt_text: str) -> list[tuple[float, str]]:
    """Parse a WebVTT file into timed cues: [(cue_start_seconds, text), ...]."""
    cues: list[tuple[float, str]] = []
    cue_start: float | None = None
    for raw in vtt_text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if "-->" in line:
            try:
                cue_start = _vtt_ts_to_seconds(
                    line.split("-->")[0].strip().split()[0]
                )
            except (ValueError, IndexError):
                cue_start = None
            continue
        if line == "WEBVTT" or line.isdigit() \
                or line.startswith(("NOTE", "Kind:", "Language:")):
            continue
        clean = re.sub(r"<[^>]+>", "", line)            # strip inline tags
        clean = clean.replace("&nbsp;", " ").strip()
        if clean and cue_start is not None:
            cues.append((cue_start, clean))
    return cues


def _probe_duration(path: Path) -> float:
    """Read a video file's duration with ffprobe; 0.0 if it cannot be read."""
    try:
        out = _run([
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "csv=p=0", str(path),
        ])
        return float(out.strip() or 0.0)
    except (RuntimeError, ValueError):
        return 0.0


def _probe_meta(url: str) -> dict:
    """Fetch a video's metadata as JSON, without downloading the video."""
    out = _run([
        "yt-dlp", "--no-playlist", "--skip-download", "--dump-single-json", url,
    ])
    return json.loads(out)


def _find_media(work: Path, stem: str, exts: set[str]) -> Path:
    """Return the downloaded media file matching `stem` in `work`."""
    for p in sorted(work.glob(f"{stem}.*")):
        if p.suffix.lower() in exts:
            return p
    raise RuntimeError(f"download produced no file ({stem}.*) in {work}")


def _find_video(work: Path, stem: str) -> Path:
    return _find_media(work, stem, _VIDEO_EXTS)


def _find_audio(work: Path, stem: str) -> Path:
    return _find_media(work, stem, _AUDIO_EXTS)


def _pick_windows(duration: float, n: int,
                  window: float) -> list[tuple[float, float]]:
    """Pick `n` non-overlapping windows of length `window`, randomly placed.

    The slack (`duration - n*window`) is split into random gaps, so the windows
    are spread unpredictably across the video but never overlap.
    """
    free = max(0.0, duration - n * window)
    offsets = sorted(random.uniform(0.0, free) for _ in range(n))
    return [(round(offsets[i] + i * window, 1), window) for i in range(n)]


def _download_whole(url: str, work: Path) -> Path:
    """Download the entire video plus its transcript into `work`."""
    _run([
        "yt-dlp", "--no-playlist", *_FRAG_ARGS,
        "-f", "bv*+ba/b", "--merge-output-format", "mp4",
        "-o", str(work / "source.%(ext)s"),
        "--write-auto-subs", "--write-subs",
        "--sub-langs", "en.*", "--sub-format", "vtt",
        url,
    ])
    return _find_video(work, "source")


def _download_window_audio(url: str, work: Path, idx: int,
                           start: float, length: float) -> Path:
    """Download just the audio of the [start, start+length] window.

    Audio is ~40x smaller than the full-resolution video, so sampling a long
    video for transcription costs seconds, not minutes.
    """
    _run([
        "yt-dlp", "--no-playlist", *_FRAG_ARGS,
        "-f", "ba/b",
        "--download-sections", f"*{start:.1f}-{start + length:.1f}",
        "-o", str(work / f"awin{idx}.%(ext)s"),
        url,
    ])
    return _find_audio(work, f"awin{idx}")


def _concat_media(parts: list[Path], work: Path, name: str) -> Path:
    """Concatenate same-codec media parts into one file (stream copy)."""
    out = work / name
    list_file = work / "windows.txt"
    list_file.write_text("".join(f"file '{p.resolve()}'\n" for p in parts))
    _run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-fflags", "+genpts",
        "-i", str(list_file), "-c", "copy", str(out),
    ])
    return out


def fetch_clip(plan: WindowPlan, start: float, length: float,
               work: Path, idx: int, tail: float = 30.0) -> Path:
    """Download the video for one chosen moment, plus a tail for the outro.

    `start`/`length` are on the sampled-window timeline (see `WindowPlan`); the
    returned file is a standalone video whose clip begins at 0. Footage is
    clamped to the end of the window the moment falls in.
    """
    k = min(int(start // plan.length), len(plan.offsets) - 1)
    src_start = plan.offsets[k] + (start - k * plan.length)
    src_end = min(src_start + length + tail, plan.offsets[k] + plan.length)
    _run([
        "yt-dlp", "--no-playlist", *_FRAG_ARGS,
        "-f", "bv*+ba/b", "--merge-output-format", "mp4",
        "--download-sections", f"*{src_start:.1f}-{src_end:.1f}",
        "-o", str(work / f"clip{idx}.%(ext)s"),
        plan.url,
    ])
    return _find_video(work, f"clip{idx}")


def download(url: str, clips: int = 1) -> SourceVideo:
    """Download `url` into .tmp/<id>/ and return a populated SourceVideo.

    Videos up to `config.INPUT_WINDOW_SECONDS` are downloaded whole. For longer
    videos only the *audio* of a minimal set of random, non-overlapping windows
    is downloaded for transcription; the clip's full-resolution video is fetched
    later (`fetch_clip`), and only around the moment actually chosen — so a
    multi-hour video never triggers a huge, slow full-resolution download.
    """
    config.TMP_DIR.mkdir(exist_ok=True)

    meta = _probe_meta(url)
    work = config.TMP_DIR / (str(meta.get("id") or "video"))
    work.mkdir(exist_ok=True)
    duration = float(meta.get("duration") or 0.0)
    window = config.INPUT_WINDOW_SECONDS

    common = dict(
        title=meta.get("title", "") or "",
        description=meta.get("description", "") or "",
        uploader=meta.get("uploader", "") or "",
    )

    if duration <= 0 or duration <= window:
        video_path = _download_whole(url, work)
        vtts = sorted(work.glob("source*.vtt"))
        cues = (_parse_vtt_cues(vtts[0].read_text(errors="ignore"))
                if vtts else [])
        return SourceVideo(path=video_path, **common,
                           duration=_probe_duration(video_path), cues=cues)

    n = min(max(1, clips), int(duration // window))
    windows = _pick_windows(duration, n, window)
    print(f"  long video ({duration / 60:.0f} min): downloading audio for "
          f"{n} random {int(window // 60)}-min window(s) — the clip video is "
          f"fetched later, only around the chosen moment(s)")
    parts = [_download_window_audio(url, work, i, s, length)
             for i, (s, length) in enumerate(windows)]
    audio_path = (parts[0] if len(parts) == 1
                  else _concat_media(parts, work, "source_audio.mp4"))
    return SourceVideo(
        path=audio_path, **common,
        duration=_probe_duration(audio_path), cues=[],
        plan=WindowPlan(url=url, offsets=[s for s, _ in windows],
                        length=window),
    )
