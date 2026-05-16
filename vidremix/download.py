"""Download a source video plus its metadata and transcript via yt-dlp."""

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import config


@dataclass
class SourceVideo:
    path: Path                       # local video file
    title: str
    description: str
    uploader: str
    duration: float                  # full source length in seconds
    cues: list[tuple[float, str]]    # timed transcript cues, [] if unavailable

    @property
    def has_transcript(self) -> bool:
        return bool(self.cues)

    def transcript_window(self, start: float, end: float) -> str:
        """Plain-text transcript for cues that begin within [start, end)."""
        out: list[str] = []
        seen: set[str] = set()
        for ts, text in self.cues:
            if ts < start or ts >= end:
                continue
            key = text.lower()
            if key not in seen:
                seen.add(key)
                out.append(text)
        return " ".join(out)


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
    """Parse a WebVTT file into timed cues: [(cue_start_seconds, text), ...].

    Timestamps are kept so the transcript can later be sliced to whichever
    window of the video a given clip is cut from.
    """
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


def download(url: str) -> SourceVideo:
    """Download `url` into .tmp/<id>/ and return a populated SourceVideo.

    The whole video is fetched along with its timed transcript, so clips can
    later be cut from any part of it.
    """
    config.TMP_DIR.mkdir(exist_ok=True)

    vid_id = _run(["yt-dlp", "--no-playlist", "--get-id", url]).strip().splitlines()[0]
    work = config.TMP_DIR / vid_id
    work.mkdir(exist_ok=True)

    _run([
        "yt-dlp",
        "--no-playlist",
        "-f", "bv*+ba/b",
        "--merge-output-format", "mp4",
        "-o", str(work / "source.%(ext)s"),
        "--write-info-json",
        "--write-auto-subs",
        "--write-subs",
        "--sub-langs", "en.*",
        "--sub-format", "vtt",
        url,
    ])

    video_candidates = [
        p for p in work.glob("source.*")
        if p.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}
    ]
    if not video_candidates:
        raise RuntimeError(f"download produced no video file in {work}")
    video_path = video_candidates[0]

    info: dict = {}
    info_path = work / "source.info.json"
    if info_path.exists():
        info = json.loads(info_path.read_text(errors="ignore"))

    cues: list[tuple[float, str]] = []
    vtts = sorted(work.glob("source*.vtt"))
    if vtts:
        cues = _parse_vtt_cues(vtts[0].read_text(errors="ignore"))

    duration = float(info.get("duration") or 0.0)
    if duration <= 0:
        duration = _probe_duration(video_path)

    return SourceVideo(
        path=video_path,
        title=info.get("title", "") or "",
        description=info.get("description", "") or "",
        uploader=info.get("uploader", "") or "",
        duration=duration,
        cues=cues,
    )
