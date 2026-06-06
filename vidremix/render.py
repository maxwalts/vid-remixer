"""Compose the final 9:16 clip with ffmpeg: caption, logo, and outro card."""

import array
import subprocess
from pathlib import Path

from . import config
from .download import SourceVideo
from .text_image import render_caption, render_outro_card

# Loudness boundaries (as a fraction of the clip's peak) between mouth shapes.
# A frame below the first boundary is closed; each further boundary crossed
# opens the mouth one shape wider. Must have len(character.MOUTH_OPEN) - 1
# entries so the resulting shape index stays valid.
_MOUTH_LEVELS = [0.10, 0.32, 0.62]

# Shared encoder settings so the main clip and outro concat cleanly with -c copy.
_VIDEO_ARGS = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
               "-pix_fmt", "yuv420p", "-r", str(config.FPS)]
_AUDIO_ARGS = ["-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2"]


def _run(cmd: list[str]) -> str:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(
            f"command failed ({proc.returncode}): {' '.join(cmd[:6])}...\n"
            f"{proc.stderr.strip()[-1500:]}"
        )
    return proc.stdout


def _has_audio(path: Path) -> bool:
    out = _run([
        "ffprobe", "-v", "error", "-select_streams", "a",
        "-show_entries", "stream=index", "-of", "csv=p=0", str(path),
    ])
    return bool(out.strip())


def _build_main(source: SourceVideo, caption_png: Path, logo: Path | None,
                out_path: Path, start: float, length: float) -> None:
    """9:16 blurred-fill conversion + caption overlay + optional logo.

    The source is cut to a `length`-second segment starting at `start`.
    """
    w, h = config.WIDTH, config.HEIGHT
    trim = ["-ss", str(start), "-t", str(length)]
    inputs = [*trim, "-i", str(source.path), "-i", str(caption_png)]
    next_idx = 2

    logo_idx = None
    if logo:
        inputs += ["-i", str(logo)]
        logo_idx = next_idx
        next_idx += 1

    has_audio = _has_audio(source.path)
    if has_audio:
        audio_map = ["-map", "0:a"]
    else:
        inputs += ["-f", "lavfi", "-i",
                   "anullsrc=channel_layout=stereo:sample_rate=44100"]
        audio_map = ["-map", f"{next_idx}:a"]
        next_idx += 1

    graph = (
        f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,"
        f"crop={w}:{h},boxblur=40:1,setsar=1[bg];"
        f"[0:v]scale={w}:{h}:force_original_aspect_ratio=decrease[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2[base];"
        f"[base][1:v]overlay=(W-w)/2:{config.CAPTION_Y}[capped]"
    )
    last = "capped"
    if logo_idx is not None:
        graph += (
            f";[{logo_idx}:v]scale=-1:{config.LOGO_HEIGHT}[logo];"
            f"[capped][logo]overlay=(W-w)/2:H-h-{config.LOGO_BOTTOM_MARGIN}[withlogo]"
        )
        last = "withlogo"
    graph += f";[{last}]fps={config.FPS},format=yuv420p[outv]"

    _run([
        "ffmpeg", "-y", *inputs,
        "-filter_complex", graph,
        "-map", "[outv]", *audio_map,
        *_VIDEO_ARGS, *_AUDIO_ARGS,
        "-shortest",
        str(out_path),
    ])


def audio_duration(path: Path) -> float:
    """Return the duration of an audio (or video) file in seconds."""
    out = _run([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "csv=p=0", str(path),
    ])
    return float(out.strip() or 0.0)


def _audio_envelope(audio_path: Path, fps: int) -> list[float]:
    """Return a per-video-frame RMS loudness level for `audio_path`."""
    sr = 16000
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(audio_path),
         "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"],
        capture_output=True,
    )
    if proc.returncode != 0:
        return []
    samples = array.array("h")
    raw = proc.stdout
    samples.frombytes(raw[: len(raw) - len(raw) % 2])

    per_frame = sr / fps
    levels: list[float] = []
    pos = 0.0
    while int(pos) < len(samples):
        chunk = samples[int(pos): int(pos + per_frame)]
        if not chunk:
            break
        rms = (sum(s * s for s in chunk) / len(chunk)) ** 0.5
        levels.append(rms)
        pos += per_frame
    return levels


def _mouth_timeline(voice: Path, fps: int, total_seconds: int) -> list[int]:
    """Per-frame mouth-shape indices (0 = closed) for the outro clip."""
    n = round(total_seconds * fps)
    levels = _audio_envelope(voice, fps)
    peak = max(levels) if levels else 0.0
    if peak <= 0:
        return [0] * n

    shapes: list[int] = []
    for lv in levels:
        frac = lv / peak
        shapes.append(sum(1 for bound in _MOUTH_LEVELS if frac >= bound))

    if len(shapes) < n:
        shapes += [0] * (n - len(shapes))
    return shapes[:n]


def _word_chunks(text: str, max_words: int) -> list[str]:
    """Split `text` into chunks of up to `max_words`, breaking at punctuation."""
    chunks: list[str] = []
    current: list[str] = []
    for word in text.split():
        current.append(word)
        ends_phrase = word[-1] in ".,!?;:—" if word else False
        if len(current) >= max_words or ends_phrase:
            chunks.append(" ".join(current))
            current = []
    if current:
        chunks.append(" ".join(current))
    return chunks or [""]


def _chunk_timeline(chunks: list[str], audio_seconds: float, fps: int,
                    n_frames: int) -> list[int]:
    """Per-frame index into `chunks`, paced across the spoken audio.

    Each chunk holds the screen for a slice of the narration proportional to
    its length, so words appear roughly as they are spoken. Frames past the
    narration (the trailing tail) hold the final chunk.
    """
    if not chunks:
        return [0] * n_frames
    weights = [max(1, len(c)) for c in chunks]
    total = sum(weights)
    ends: list[float] = []          # cumulative end fraction of each chunk
    cum = 0
    for wt in weights:
        cum += wt
        ends.append(cum / total)

    audio_frames = max(1, round(audio_seconds * fps))
    timeline: list[int] = []
    for f in range(n_frames):
        frac = min(1.0, (f + 0.5) / audio_frames)
        ci = 0
        while ci < len(ends) - 1 and frac > ends[ci]:
            ci += 1
        timeline.append(ci)
    return timeline


def _write_outro_concat(frames: list[tuple[int, int]],
                        cards: dict[tuple[int, int], Path],
                        fps: int, work: Path) -> Path:
    """Write an ffmpeg concat list, collapsing equal (chunk, shape) frames."""
    runs: list[list] = []
    for key in frames:
        if runs and runs[-1][0] == key:
            runs[-1][1] += 1
        else:
            runs.append([key, 1])

    lines: list[str] = []
    for key, count in runs:
        lines.append(f"file '{cards[key].resolve()}'")
        lines.append(f"duration {count / fps:.4f}")
    # the concat demuxer ignores the final duration; repeat the last image
    lines.append(f"file '{cards[runs[-1][0]].resolve()}'")

    list_file = work / "outro_frames.txt"
    list_file.write_text("\n".join(lines) + "\n")
    return list_file


def _build_outro_bg(source: SourceVideo, work: Path, start_after: float,
                    seconds: int) -> Path:
    """9:16 blurred-fill background for the outro.

    The clip stays on screen: this is the source video continuing on past the
    clip's end. If the video ends before `seconds` are up, its last frame is
    frozen to fill the rest.
    """
    w, h = config.WIDTH, config.HEIGHT
    out = work / "outro_bg.mp4"
    # never seek past the end; if the clip ended at the video's end this lands
    # on the final moment and tpad simply freezes it.
    seek = min(start_after, max(0.0, source.duration - 0.2))
    graph = (
        f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,"
        f"crop={w}:{h},boxblur=40:1,setsar=1[bg];"
        f"[0:v]scale={w}:{h}:force_original_aspect_ratio=decrease[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2,"
        f"tpad=stop_mode=clone:stop_duration={seconds},"
        f"fps={config.FPS},format=yuv420p[v]"
    )
    _run([
        "ffmpeg", "-y",
        "-ss", f"{seek:.3f}", "-i", str(source.path),
        "-filter_complex", graph,
        "-map", "[v]", "-an",
        *_VIDEO_ARGS, "-t", str(seconds),
        str(out),
    ])
    return out


def _build_outro(source: SourceVideo, commentary: str, font_path: str,
                 work: Path, seconds: int, voice: Path | None,
                 footer: str | None, start_after: float,
                 out_path: Path) -> None:
    """Render the outro: the commentary overlay composited on the clip footage.

    The clip is left on screen — the source video continues past the clip's
    end behind the commentary text and character. With `voice`, the figure's
    mouth animates to the narration; without it, the card is silent.
    """
    w, h = config.WIDTH, config.HEIGHT
    bg = _build_outro_bg(source, work, start_after, seconds)

    if voice is None:
        png = render_outro_card(commentary, font_path, work / "outro.png",
                                footer=footer, with_figure=True,
                                mouth_shape=0)
        _run([
            "ffmpeg", "-y",
            "-i", str(bg),
            "-loop", "1", "-i", str(png),
            "-f", "lavfi", "-i",
            "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-filter_complex",
            f"[1:v]scale={w}:{h},setsar=1[ov];"
            f"[0:v][ov]overlay=format=auto[v]",
            "-map", "[v]", "-map", "2:a",
            *_VIDEO_ARGS, *_AUDIO_ARGS,
            "-t", str(seconds),
            str(out_path),
        ])
        return

    # Reveal the commentary a few words at a time, in sync with the narration.
    # Each video frame is a (chunk, mouth-shape) pair; render one transparent
    # overlay per distinct pair and let the concat list place them in time.
    fps = config.FPS
    n_frames = round(seconds * fps)
    mouth = _mouth_timeline(voice, fps, seconds)
    chunks = _word_chunks(commentary, config.OUTRO_REVEAL_MAX_WORDS)
    chunk_idx = _chunk_timeline(chunks, audio_duration(voice), fps, n_frames)

    frames = list(zip(chunk_idx, mouth))
    cards: dict[tuple[int, int], Path] = {}
    for ci, ms in set(frames):
        card = work / f"outro_c{ci}_m{ms}.png"
        render_outro_card(chunks[ci], font_path, card, footer=footer,
                          with_figure=True, mouth_shape=ms,
                          font_size=config.OUTRO_REVEAL_FONT_SIZE)
        cards[(ci, ms)] = card

    list_file = _write_outro_concat(frames, cards, fps, work)

    _run([
        "ffmpeg", "-y",
        "-i", str(bg),
        "-f", "concat", "-safe", "0", "-i", str(list_file),
        "-i", str(voice),
        "-filter_complex",
        f"[1:v]fps={fps},scale={w}:{h},setsar=1[ov];"
        f"[0:v][ov]overlay=format=auto[v]",
        "-af", "apad",
        "-map", "[v]", "-map", "2:a",
        *_VIDEO_ARGS, *_AUDIO_ARGS,
        "-t", str(seconds),
        str(out_path),
    ])


def _concat(parts: list[Path], out_path: Path, work: Path) -> None:
    list_file = work / "concat.txt"
    list_file.write_text("".join(f"file '{p.resolve()}'\n" for p in parts))
    _run([
        "ffmpeg", "-y",
        "-f", "concat", "-safe", "0",
        "-fflags", "+genpts",
        "-i", str(list_file),
        "-c", "copy",
        str(out_path),
    ])


def build(source: SourceVideo, caption_text: str, commentary: str,
          out_path: Path, font_path: str, logo: Path | None = None,
          clip_start: float = 0.0, clip_length: float | None = None,
          outro_seconds: int | None = None,
          footer: str | None = None,
          voice: Path | None = None) -> Path:
    """Render the finished clip and return its path.

    The source is cut to `clip_length` seconds starting at `clip_start`
    (a random length if not given). `outro_seconds` defaults to the
    commentary's reading time. `voice` is an optional narration audio file
    the outro stick figure lip-syncs to.
    """
    work = source.path.parent
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if clip_length is None:
        clip_length = config.random_clip_seconds()
    if outro_seconds is None:
        outro_seconds = config.outro_seconds_for(commentary)

    caption_png = render_caption(caption_text, font_path, work / "caption.png")

    main_clip = work / "main.mp4"
    outro_clip = work / "outro.mp4"
    _build_main(source, caption_png, logo, main_clip, clip_start, clip_length)
    _build_outro(source, commentary, font_path, work, outro_seconds, voice,
                 footer, clip_start + clip_length, outro_clip)
    _concat([main_clip, outro_clip], out_path, work)

    return out_path
