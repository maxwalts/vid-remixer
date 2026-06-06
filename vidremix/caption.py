"""Generate engagement-hook captions and additive commentary with the Claude API."""

import json
import random
import sys
from dataclasses import dataclass

from anthropic import Anthropic

from . import config
from .download import SourceVideo

# Ordered list of hook strategies. Keys must match the JSON Claude returns.
STRATEGIES = ["cliffhanger", "controversial", "polarizing", "descriptive"]

STRATEGY_LABELS = {
    "cliffhanger": "Cliffhanger (withholds context)",
    "controversial": "Controversial implication",
    "polarizing": "Polarizing 50/50 split",
    "descriptive": "Plain description",
}

SYSTEM_PROMPT = """You write captions for short-form vertical social videos. \
Your captions sit as a single overlaid line of text at the top of the video and \
are designed to drive comments, replies, and shares.

You are given a video's title, description, uploader, and (when available) a \
transcript. Produce caption options using FOUR distinct strategies, plus a block \
of additive commentary.

The four hook strategies:
1. "cliffhanger" - Tell only the FIRST part of the story the video shows. Leave \
   out the payoff so viewers comment to ask what happens or watch to find out.
2. "controversial" - State a controversial implication of what the video shows. \
   It should feel like a claim people will argue with, without being hateful, \
   defamatory, or false about real people.
3. "polarizing" - Frame the video so the audience splits as close to 50/50 as \
   possible, with both sides feeling strongly. It does NOT need to be negative - \
   a fun "team A vs team B" framing counts. Avoid demographic or identity-based \
   wedges.
4. "descriptive" - Plainly and accurately state what is happening in the video. \
   No exaggeration, no withheld context.

The "commentary" field is ADDITIVE COMMENTARY shown on an outro card after the \
clip. It must offer a UNIQUE PERSPECTIVE on the content: say something NEW that \
the video itself did not - an insight the viewer would not have reached on their \
own, or a lesson the clip teaches. Do not summarize or restate what happened; \
add a fresh angle, a deeper takeaway, or a principle worth remembering. Keep it \
VERY SHORT: one or two brief sentences, roughly 12-20 words, that can be spoken \
aloud in 5-8 seconds. It must still be a COMPLETE, self-contained thought - a \
finished idea, never a fragment or a teaser. Make every word count.

Voice: Across every field, use in-group language native to this video's specific \
community or subculture - the slang, references, and framing an insider audience \
would use - so the captions read as made by someone in that world, not an \
outsider describing it.

The final clip is a short segment cut from somewhere in the source video; the \
user message states its exact length and where in the video it falls. Your \
captions and commentary must describe ONLY what happens within that segment. \
Never reference events outside it, and never imply a payoff the trimmed clip \
does not actually show - the cliffhanger should pay off (or be revealed) \
within that segment or in your commentary, not in unseen footage.

The transcript lines are timestamped with absolute video time. Use that \
ordering: keep the cliffhanger's setup and (withheld) payoff in the order they \
actually occur, and anchor the commentary to what happens first vs. last within \
the clip rather than to the video as a whole.

Constraints: Each hook is ONE line, ideally under 18 words. Do not fabricate \
facts not supported by the provided material. Do not target protected groups.

Respond with ONLY a JSON object, no prose, no markdown fences, in exactly this shape:
{
  "hooks": {
    "cliffhanger": "...",
    "controversial": "...",
    "polarizing": "...",
    "descriptive": "..."
  },
  "commentary": "..."
}"""


@dataclass
class Captions:
    hooks: dict[str, str]      # strategy -> caption text
    commentary: str

    @property
    def usage_note(self) -> str:
        return ""


def _extract_json(text: str) -> dict:
    """Pull the first complete JSON object out of a model response."""
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("no JSON object found in response")
    return json.loads(text[start : end + 1])


def _to_captions(data: dict) -> Captions:
    hooks = data["hooks"]
    missing = [s for s in STRATEGIES if s not in hooks or not str(hooks[s]).strip()]
    if missing:
        raise KeyError(f"missing/empty hooks: {', '.join(missing)}")
    commentary = str(data.get("commentary", "")).strip()
    if not commentary:
        raise KeyError("missing/empty commentary")
    return Captions(
        hooks={s: str(hooks[s]).strip() for s in STRATEGIES},
        commentary=commentary,
    )


def fmt_timestamp(seconds: float) -> str:
    """Format a number of seconds as M:SS."""
    m, s = divmod(int(round(seconds)), 60)
    return f"{m}:{s:02d}"


MOMENTS_SYSTEM_PROMPT = """You are a short-form video editor. Given the full \
timestamped transcript of a source video, you choose the moments most worth \
clipping for a vertical social video.

Pick the spans with the highest stop-the-scroll potential: emotionally charged, \
surprising, funny, dramatic, heated, or eminently quotable language — the parts \
a viewer would screenshot or send to a friend. Reject slow setup, filler, \
intros/outros, sponsor reads, and rambling. A boring but well-timed span is a \
worse pick than a slightly rougher but genuinely gripping one.

Each chosen moment must be a single CONTIGUOUS span, start and end on natural \
boundaries (a complete thought, not mid-sentence), stay within the video's \
length, and not overlap another chosen moment.

Respond with ONLY a JSON object, no prose, no markdown fences:
{
  "moments": [
    {"start": <seconds>, "length": <seconds>, "reason": "<why this span grips>"}
  ]
}
Order the moments best-first."""


def _clean_moments(raw: object, duration: float, lo: float, hi: float,
                   count: int) -> list[tuple[float, float, str]]:
    """Validate model-proposed moments into (start, length, reason) tuples.

    Moments that overlap an already-accepted span are dropped, so every clip
    comes from a distinct part of the video even if the model repeats itself.
    """
    out: list[tuple[float, float, str]] = []
    for m in raw if isinstance(raw, list) else []:
        if not isinstance(m, dict):
            continue
        try:
            start = float(m["start"])
            length = float(m["length"])
        except (KeyError, TypeError, ValueError):
            continue
        length = max(lo, min(hi, length))
        start = max(0.0, min(start, max(0.0, duration - length)))
        if length <= 0:
            continue
        # Skip spans that overlap one we already kept (model sometimes
        # returns the same / near-identical moment more than once).
        if any(start < o_start + o_len and o_start < start + length
               for o_start, o_len, _ in out):
            continue
        reason = str(m.get("reason", "")).strip()
        out.append((round(start, 1), round(length, 1), reason))
        if len(out) >= count:
            break
    return out


def _fill_non_overlapping(picked: list[tuple[float, float]], duration: float,
                          length: float | None,
                          count: int) -> list[tuple[float, float]]:
    """Pad `picked` up to `count` windows that overlap neither each other
    nor the existing picks, drawing each from the largest remaining gap."""
    picked = list(picked)
    while len(picked) < count:
        # Free intervals: the parts of 0..duration no window covers yet.
        busy = sorted((s, s + l) for s, l in picked)
        gaps: list[tuple[float, float]] = []
        cursor = 0.0
        for s, e in busy:
            if s > cursor:
                gaps.append((cursor, s))
            cursor = max(cursor, e)
        if duration > cursor:
            gaps.append((cursor, duration))

        clip_len = length if length is not None else config.random_clip_seconds()
        # Largest gap that can hold a clip; shrink the clip if none fits.
        gaps.sort(key=lambda g: g[1] - g[0], reverse=True)
        if not gaps:
            break
        lo, hi = gaps[0]
        # No gap big enough for a usable clip — stop padding rather than
        # emit a sliver; the caller copes with fewer than `count` windows.
        if hi - lo < min(clip_len, config.MIN_CLIP_SECONDS):
            break
        clip_len = min(clip_len, hi - lo)
        start = random.uniform(lo, hi - clip_len)
        picked.append((round(start, 1), round(clip_len, 1)))
    picked.sort()
    return picked


def find_moments(source: SourceVideo, count: int, length: float | None = None,
                 model: str | None = None) -> list[tuple[float, float]]:
    """Pick the `count` most engaging (start, length) spans of the source video.

    Scores the transcript in `source.cues` with Claude and returns the strongest
    moments. Falls back to evenly-spread random windows (`config.plan_segments`)
    when there is no transcript or the model call fails.
    """
    duration = source.duration
    if not source.cues:
        print("  no transcript available; using evenly-spread random windows")
        return config.plan_segments(duration, count, length)

    lo = length if length is not None else config.MIN_CLIP_SECONDS
    hi = length if length is not None else config.MAX_CLIP_SECONDS
    transcript = "\n".join(
        f"[{fmt_timestamp(ts)}] {text}" for ts, text in sorted(source.cues)
    )[:16000]
    span = (f"exactly {length:g} seconds long" if length is not None
            else f"between {lo:g} and {hi:g} seconds long")
    user_content = (
        f"Source video: {source.title or '(unknown)'} "
        f"(uploader: {source.uploader or 'unknown'}), about "
        f"{int(round(duration))}s long.\n\n"
        f"Choose the {count} best moment(s) to clip. Each moment must be {span}, "
        f"and start+length must stay within 0..{int(duration)}s.\n\n"
        f"Full timestamped transcript:\n{transcript}"
    )

    try:
        client = Anthropic(api_key=config.get_api_key())
        resp = client.messages.create(
            model=model or config.DEFAULT_MODEL,
            max_tokens=1000,
            system=[
                {
                    "type": "text",
                    "text": MOMENTS_SYSTEM_PROMPT,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            messages=[{"role": "user", "content": user_content}],
        )
        text = "".join(b.text for b in resp.content if b.type == "text")
        moments = _clean_moments(
            _extract_json(text).get("moments"), duration, lo, hi, count)
        if moments:
            picked = [(start, length_) for start, length_, _ in moments]
            if len(picked) < count:
                # Model returned too few distinct moments (often duplicates
                # of one span); top up with non-overlapping random windows
                # so every clip still comes from a different part.
                print(f"  only {len(picked)} distinct moment(s) found; "
                      f"filling {count - len(picked)} more from other parts")
                picked = _fill_non_overlapping(picked, duration, length, count)
            for i, (start, length_) in enumerate(picked, 1):
                reason = next((r for s, _, r in moments if s == start), "")
                print(f"  moment {i}: {length_:g}s from {fmt_timestamp(start)}"
                      f"{' — ' + reason if reason else ''}")
            return picked
        raise ValueError("no usable moments in response")
    except Exception as exc:  # noqa: BLE001 - degrade to random windows
        print(f"  warning: moment selection failed ({exc}); "
              f"using evenly-spread random windows", file=sys.stderr)
        return config.plan_segments(duration, count, length)


def generate(source: SourceVideo, start: float, length: float,
             model: str | None = None):
    """Return (Captions, usage) for one (start, length) segment of a video."""
    client = Anthropic(api_key=config.get_api_key())
    model = model or config.DEFAULT_MODEL

    end = start + length
    transcript = source.transcript_window(start, end)[:6000]
    secs = int(round(length))
    user_content = (
        f"Video title: {source.title or '(unknown)'}\n"
        f"Uploader: {source.uploader or '(unknown)'}\n"
        f"Description:\n{(source.description or '(none)')[:1500]}\n\n"
        f"The final clip is a {secs}-second segment running from "
        f"{fmt_timestamp(start)} to {fmt_timestamp(end)} in this video. Write "
        f"the caption and commentary so they make sense for that segment "
        f"alone.\n\n"
        f"Timestamped transcript of that segment — each line is [M:SS] "
        f"absolute video time (may be partial or empty):\n"
        f"{transcript or '(no transcript available - work from title and description)'}"
    )
    messages = [{"role": "user", "content": user_content}]

    last_error: Exception | None = None
    for attempt in range(2):
        resp = client.messages.create(
            model=model,
            max_tokens=1500,
            system=[
                {
                    "type": "text",
                    "text": SYSTEM_PROMPT,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            messages=messages,
        )
        text = "".join(b.text for b in resp.content if b.type == "text")
        try:
            return _to_captions(_extract_json(text)), resp.usage
        except (ValueError, KeyError, json.JSONDecodeError) as exc:
            last_error = exc
            messages.append({"role": "assistant", "content": text})
            messages.append({
                "role": "user",
                "content": (
                    "That response was not valid JSON matching the required schema "
                    f"({exc}). Reply with ONLY the JSON object."
                ),
            })

    raise RuntimeError(f"Claude did not return valid caption JSON: {last_error}")
