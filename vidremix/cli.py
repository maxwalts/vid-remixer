"""vidremix command-line entry point."""

import argparse
import random
import re
import shutil
import sys
from dataclasses import replace
from pathlib import Path

from . import caption, config, download, render, transcribe, tts


def slugify(title: str) -> str:
    s = re.sub(r"[^\w\s-]", "", title or "").strip().lower()
    s = re.sub(r"[\s_-]+", "-", s)
    return s[:60].strip("-") or "clip"


def _require_tools() -> None:
    missing = [t for t in ("yt-dlp", "ffmpeg", "ffprobe") if not shutil.which(t)]
    if missing:
        raise RuntimeError(
            f"required tool(s) not found on PATH: {', '.join(missing)}"
        )


def _pick_hook(caps: caption.Captions, strategy: str, assume_yes: bool) -> tuple[str, str]:
    """Return (strategy, caption_text) chosen by the user or by flags."""
    if strategy != "auto":
        return strategy, caps.hooks[strategy]

    print("\nHook caption options:\n")
    for i, strat in enumerate(caption.STRATEGIES, 1):
        print(f"  {i}. [{caption.STRATEGY_LABELS[strat]}]")
        print(f"     {caps.hooks[strat]}\n")

    if assume_yes:
        default = "descriptive"
        print(f"--yes set: using '{caption.STRATEGY_LABELS[default]}'.")
        return default, caps.hooks[default]

    while True:
        raw = input(f"Pick a hook [1-{len(caption.STRATEGIES)}]: ").strip()
        if raw.isdigit() and 1 <= int(raw) <= len(caption.STRATEGIES):
            strat = caption.STRATEGIES[int(raw) - 1]
            return strat, caps.hooks[strat]
        print("Please enter a valid number.")


def _confirm_commentary(commentary: str, assume_yes: bool) -> str:
    print("\nAdditive commentary (outro card):\n")
    print(f"  {commentary}\n")
    if assume_yes:
        return commentary
    raw = input("Press Enter to accept, or type a replacement:\n> ").strip()
    return raw or commentary


def _render_clip(source: download.SourceVideo, start: float, length: float,
                 index: int, args, font_path: str,
                 logo_path: Path | None) -> Path:
    """Caption, narrate, and render one clip segment; return its output path."""
    print(f"\n=== Clip {index}: {length:g}s from "
          f"{caption.fmt_timestamp(start)} ===")

    print(f"Generating captions with {args.model} ...")
    caps, usage = caption.generate(source, start, length, model=args.model)
    cached = getattr(usage, "cache_read_input_tokens", 0) or 0
    print(f"  tokens in/out: {usage.input_tokens}/{usage.output_tokens} "
          f"(cache read: {cached})")

    strategy, hook_text = _pick_hook(caps, args.strategy, args.yes)
    commentary = _confirm_commentary(caps.commentary, args.yes)

    # For a long source only window audio was downloaded; now that a moment is
    # chosen, fetch just that moment's video (plus a tail for the outro). The
    # fetched clip is standalone, so it is rendered from offset 0.
    render_source, clip_start, clip_length = source, start, length
    if source.plan is not None:
        print("Fetching clip video for the chosen moment ...")
        clip_video = download.fetch_clip(source.plan, start, length,
                                         source.path.parent, index)
        render_source = replace(source, path=clip_video, plan=None,
                                duration=render.audio_duration(clip_video))
        clip_start, clip_length = 0.0, length

    voice_path = None
    if not args.no_voice:
        try:
            print("Synthesizing outro narration with ElevenLabs ...")
            voice_path = tts.synthesize(
                commentary, source.path.parent / f"voice{index}.mp3")
        except Exception as exc:  # noqa: BLE001 - narration is optional
            print(f"  warning: narration unavailable ({exc}); "
                  f"the stick figure will be silent", file=sys.stderr)

    if voice_path is not None:
        # the outro must last the full narration, then hold the final card a
        # beat so the loop point reads as a clean, deliberate cut
        outro_seconds = (int(round(render.audio_duration(voice_path)))
                         + config.OUTRO_HOLD_SECONDS)
    elif args.outro_seconds is not None:
        outro_seconds = args.outro_seconds
    else:
        outro_seconds = config.outro_seconds_for(commentary)

    out_path = (Path(args.output_dir)
                / f"{slugify(source.title)}-{index}-{strategy}.mp4")
    speaking = "speaking" if voice_path else "silent"
    print(f"Rendering -> {out_path}")
    print(f"  outro card: {outro_seconds}s ({speaking} stick figure)")
    render.build(
        source=render_source,
        caption_text=hook_text,
        commentary=commentary,
        out_path=out_path,
        font_path=font_path,
        logo=logo_path,
        clip_start=clip_start,
        clip_length=clip_length,
        outro_seconds=outro_seconds,
        footer=args.footer,
        voice=voice_path,
    )
    return out_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vidremix",
        description="Re-caption a video into a vertical engagement clip "
                    "with an additive commentary outro.",
    )
    parser.add_argument("url", help="source video URL (anything yt-dlp supports)")
    parser.add_argument("--logo", help="path to a sponsor logo image (PNG)")
    parser.add_argument("--strategy", default="auto",
                        choices=["auto", *caption.STRATEGIES],
                        help="hook strategy; 'auto' prompts you to pick")
    parser.add_argument("--clips", type=int, default=config.DEFAULT_CLIP_COUNT,
                        help="number of clips to cut, taken from the best "
                             f"moments in the video (default "
                             f"{config.DEFAULT_CLIP_COUNT})")
    parser.add_argument("--outro-seconds", type=int, default=None,
                        help="duration of the commentary outro card "
                             "(default: scaled to the commentary word count)")
    parser.add_argument("--max-seconds", type=float, default=None,
                        help="fixed clip length in seconds "
                             f"(default: chosen per moment within "
                             f"{config.MIN_CLIP_SECONDS:g}-"
                             f"{config.MAX_CLIP_SECONDS:g}s)")
    parser.add_argument("--model", default=config.DEFAULT_MODEL,
                        help="Anthropic model for caption generation")
    parser.add_argument("--font", default=None,
                        help="path to a .ttf/.ttc font (defaults to bundled Roboto Bold)")
    parser.add_argument("--footer", default=None,
                        help="optional handle/footer text on the outro card")
    parser.add_argument("--no-voice", action="store_true",
                        help="skip ElevenLabs narration (silent stick figure)")
    parser.add_argument("--output-dir", default=str(config.OUTPUT_DIR),
                        help="directory for the finished clip")
    parser.add_argument("--keep-tmp", action="store_true",
                        help="keep the per-run .tmp working directory")
    parser.add_argument("--yes", action="store_true",
                        help="skip interactive prompts (non-interactive run)")
    args = parser.parse_args(argv)

    try:
        # reseed from fresh OS entropy so every run picks different random
        # 5-minute windows / clip lengths — runs never repeat the same output
        random.seed()
        _require_tools()
        config.get_api_key()  # fail fast before downloading
        font_path = config.resolve_font(args.font)

        logo_path = None
        if args.logo:
            logo_path = Path(args.logo).expanduser()
            if not logo_path.exists():
                raise RuntimeError(f"logo not found: {logo_path}")

        print(f"Downloading: {args.url}")
        source = download.download(args.url, clips=args.clips)
        print(f"  title: {source.title}")
        print(f"  duration: {source.duration:g}s")

        print("Transcribing audio with Whisper ...")
        try:
            cues = transcribe.transcribe_video(source.path)
        except Exception as exc:  # noqa: BLE001 - degrade to yt-dlp subtitles
            print(f"  warning: transcription failed ({exc})", file=sys.stderr)
            cues = []
        if cues:
            source.cues = cues  # the Whisper transcript supersedes yt-dlp subs
        print(f"  transcript: {len(source.cues)} line(s)"
              f"{'' if source.cues else ' (none - metadata only)'}")

        print(f"Finding the {args.clips} best moment(s) to clip ...")
        segments = caption.find_moments(source, count=args.clips,
                                        length=args.max_seconds,
                                        model=args.model)

        outputs = [
            _render_clip(source, start, length, i, args, font_path, logo_path)
            for i, (start, length) in enumerate(segments, 1)
        ]

        print("\nDone:")
        for p in outputs:
            print(f"  {p}")

        if not args.keep_tmp:
            shutil.rmtree(source.path.parent, ignore_errors=True)

        return 0

    except KeyboardInterrupt:
        print("\nAborted.", file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001 - top-level CLI guard
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
