# vid-remixer

A Python CLI that turns a source video into vertical (9:16) clips designed to
drive comments and interaction: it downloads the video, transcribes it, picks
its strongest moments, has Claude write engagement-hook caption options plus
a block of *additive commentary* for each, you pick one, and ffmpeg renders the
finished clips — caption at the top, optional sponsor logo at the bottom, and a
commentary outro card appended.

## How it works

```
URL → yt-dlp download → Whisper transcript → Claude picks the best moments
    → for each: Claude (hooks + commentary) → you pick → ElevenLabs TTS
    → ffmpeg render → output/*.mp4
```

The video is transcribed locally with Whisper, then Claude scores that
transcript and **picks the most gripping moments** — the surprising, charged,
quotable spans — instead of cutting random windows. Set how many clips to cut
with `--clips`; if there is no transcript it falls back to evenly-spread random
windows. Every clip is **6–11 seconds** long (fix it
with `--max-seconds`), and the commentary outro is a single short thought
(spoken in 5–8 seconds), so the whole clip stays **under ~20 seconds** — short
enough to loop and rack up replays.

Videos longer than **5 minutes** are never downloaded whole: only a few random,
non-overlapping 5-minute windows (one per requested clip) are fetched with
yt-dlp's `--download-sections` and stitched together, so a long source — a
57-minute Twitch VOD, say — doesn't trigger a huge, slow download.

Four hook strategies are generated for every clip:

- **cliffhanger** — tells only the first part of the story, withholding the payoff
- **controversial** — states a controversial implication of the video
- **polarizing** — frames the video to split the audience ~50/50
- **descriptive** — plainly states what is happening

The **additive commentary** is rendered as an outro card after the clip. It is
required on every render: it is the transformative material that makes the
output its own piece rather than a straight re-upload.

A large stick figure in the bottom-left corner of the outro card **speaks the
commentary**: the text is sent to ElevenLabs for text-to-speech, and the
figure's mouth cycles through a few primitive shapes in time with the narration
audio. The card lasts as long as the narration. If no `ELEVENLABS_API_KEY` is
set (or `--no-voice` is passed), the figure still appears but stays silent, and
the card duration falls back to the commentary's estimated reading time
(`--outro-seconds`).

> **ElevenLabs note:** free plans can only use *default* voices via the API, not
> *library* voices. The default (`Liam`) works on free plans; set
> `ELEVENLABS_VOICE_ID` in `.env` to pick another.

## Setup

Requires `yt-dlp` and `ffmpeg` on your PATH (both installed via Homebrew here).
The `cairosvg` dependency (used to render the outro commentary character) needs
the system Cairo library — `brew install cairo` on macOS. The first run also
downloads a local Whisper model (~150 MB) used to transcribe each clip.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt   # or: .venv/bin/pip install -e .
cp .env.example .env                        # add ANTHROPIC_API_KEY (required)
                                             # and ELEVENLABS_API_KEY (narration)
```

## Usage

```sh
# interactive: prompts you to pick a hook and confirm the commentary
.venv/bin/python -m vidremix "<video-url>"

# preselect a strategy, add a sponsor logo, run non-interactively
.venv/bin/python -m vidremix "<video-url>" \
    --strategy polarizing --logo path/to/logo.png --yes
```

Installed as a package (`pip install -e .`), the `vidremix` command is also
available directly.

### Options

| Flag | Description |
|------|-------------|
| `--strategy` | `auto` (default, prompts) or one of the four strategies |
| `--clips N` | number of clips from different parts of the video (default 3) |
| `--logo PATH` | sponsor logo overlaid bottom-center |
| `--outro-seconds N` | commentary card duration (default: scaled to word count) |
| `--max-seconds N` | fixed clip length (default: each clip a random 7–15s) |
| `--model NAME` | Anthropic model (default `claude-sonnet-4-6`) |
| `--font PATH` | `.ttf`/`.ttc` font (defaults to a macOS system font) |
| `--footer TEXT` | handle/footer text on the outro card |
| `--no-voice` | skip ElevenLabs narration (silent stick figure) |
| `--output-dir DIR` | output directory (default `output/`) |
| `--keep-tmp` | keep the per-run `.tmp` working directory |
| `--yes` | skip prompts (uses `--strategy` or `descriptive`) |

## A note on rights

`vid-remixer` enforces the additive-commentary step, but it cannot grant you
rights to a source video. Downloading and re-publishing videos you do not own or
have a license for is copyright infringement and can get accounts struck or
banned, commentary or not. Use it on your own content, licensed/Creative Commons
material, or clips you have permission to remix.
