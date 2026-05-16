"""Generate engagement-hook captions and additive commentary with the Claude API."""

import json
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
clip. It must add genuine value the original video did not: context, a takeaway, \
an opinion, or the missing payoff. 2-4 sentences. This is what makes the clip \
transformative rather than a re-upload, so it must be substantive.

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
        f"Transcript of that segment (may be partial or empty):\n"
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
