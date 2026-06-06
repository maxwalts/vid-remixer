"""Render caption and outro-card PNGs with Pillow."""

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import character, config


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont,
          max_width: float) -> list[str]:
    """Greedy word-wrap to fit `max_width` pixels per line."""
    lines: list[str] = []
    current = ""
    for word in text.split():
        trial = f"{current} {word}".strip()
        if draw.textlength(trial, font=font) <= max_width or not current:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines or [""]


def render_caption(text: str, font_path: str, out_path: Path,
                   width: int | None = None) -> Path:
    """Render a hook caption as a transparent PNG with a rounded text band."""
    width = width or config.WIDTH
    side_margin, pad_x, pad_y = 48, 40, 30
    font_size = 58
    max_band_w = width - 2 * side_margin
    max_text_w = max_band_w - 2 * pad_x

    font = ImageFont.truetype(font_path, font_size)
    probe = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
    lines = _wrap(probe, text, font, max_text_w)

    ascent, descent = font.getmetrics()
    line_h = ascent + descent + 12
    text_w = max(probe.textlength(line, font=font) for line in lines)
    text_h = line_h * len(lines)

    band_w = int(min(max_band_w, text_w + 2 * pad_x))
    band_h = int(text_h + 2 * pad_y)

    img = Image.new("RGBA", (band_w, band_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([0, 0, band_w - 1, band_h - 1], radius=26,
                           fill=(0, 0, 0, 168))

    y = pad_y
    for line in lines:
        lw = draw.textlength(line, font=font)
        draw.text(((band_w - lw) / 2, y), line, font=font,
                  fill=(255, 255, 255, 255))
        y += line_h

    img.save(out_path)
    return out_path


_TEXT_COLOR = (244, 244, 248)
_OUTLINE = (156, 175, 136, 255)     # sage outline, matching the character's bow tie
_FOOTER_STROKE = (0, 0, 0, 235)     # subtle dark outline for the small footer

# The outro card is a transparent overlay composited onto the clip footage. A
# light scrim dims the clip just enough to unify the frame without hiding it.
_SCRIM = (10, 10, 14, 82)

# The character is composited straight onto the footage (no backing panel),
# anchored in the bottom-right corner and bleeding off the bottom edge.
_FIGURE_MARGIN_X = 40               # gap between the figure and the right edge
_FIGURE_BLEED_Y = 70                # px the figure runs past the bottom edge


def _draw_speaker(img: Image.Image, w: int, h: int, mouth_shape: int) -> int:
    """Composite the character into the bottom-right corner of RGBA `img`.

    The character is rasterized from `assets/talking_head.svg` (see
    `character.py`); `mouth_shape` (0 = closed .. 3 = widest) selects the mouth
    variant so successive frames animate his speech. Returns the y of the
    figure's top edge — the hard floor the commentary text must stay above so
    the two never overlap. Best-effort: on failure no figure is drawn.
    """
    try:
        char = character.character_image(mouth_shape, config.OUTRO_FIGURE_WIDTH)
    except Exception as exc:  # noqa: BLE001 - the figure is decorative
        print(f"warning: could not render commentary character ({exc})",
              file=sys.stderr)
        return h - 150

    # crop the SVG's transparent margins so the figure sits tight in the corner
    bbox = char.getbbox()
    if bbox:
        char = char.crop(bbox)

    cw, ch = char.size
    x, y = w - _FIGURE_MARGIN_X - cw, h - ch + _FIGURE_BLEED_Y
    img.alpha_composite(char, (x, y))
    return y


def _fit_text(draw: ImageDraw.ImageDraw, text: str, font_path: str,
              max_size: int, max_w: float, max_h: float
              ) -> tuple[ImageFont.FreeTypeFont, list[str], int]:
    """Largest font (<= max_size) whose wrapped block fits within max_w x max_h.

    Shrinking the type when the text would be too tall is what guarantees the
    commentary never grows down into the figure.
    """
    size = max_size
    while True:
        font = ImageFont.truetype(font_path, size)
        lines = _wrap(draw, text, font, max_w)
        ascent, descent = font.getmetrics()
        line_h = ascent + descent + 20
        widest = max(draw.textlength(line, font=font) for line in lines)
        if size <= 30 or (line_h * len(lines) <= max_h and widest <= max_w):
            return font, lines, line_h
        size -= 6


def render_outro_card(commentary: str, font_path: str, out_path: Path,
                      footer: str | None = None, with_figure: bool = False,
                      mouth_shape: int = 0, font_size: int = 60) -> Path:
    """Render the outro overlay — commentary text and character on transparency.

    The result is a transparent RGBA PNG meant to be composited over the clip
    footage (the clip stays on screen behind it). `commentary` is whatever text
    the card should show — the whole commentary, or just the few words currently
    being narrated. When `with_figure` is set, the talking-head character is
    placed bottom-right; `mouth_shape` picks its mouth shape so successive
    frames animate speech. The text is laid out in the band above the figure and
    shrunk to fit, so text and figure are never allowed to overlap.
    """
    w, h = config.WIDTH, config.HEIGHT
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # a light scrim over the whole frame, then the figure (which owns the
    # bottom-right and reports the y above which the text must stay)
    draw.rectangle([0, 0, w, h], fill=_SCRIM)
    text_floor = h - 150
    if with_figure:
        text_floor = _draw_speaker(img, w, h, mouth_shape)

    # commentary: a left-aligned column in the band above the figure
    margin_x, top, gap = 100, 168, 60
    max_text_w = w - 2 * margin_x
    zone_h = max(140, text_floor - gap - top)
    font, lines, line_h = _fit_text(draw, commentary, font_path, font_size,
                                    max_text_w, zone_h)
    block_h = line_h * len(lines)
    y = top + max(0, (zone_h - block_h) // 2)

    # commentary, in a thin sage outline so it pops against any footage
    stroke = max(4, font.size // 16)
    for line in lines:
        draw.text((margin_x, y), line, font=font, fill=_TEXT_COLOR,
                  stroke_width=stroke, stroke_fill=_OUTLINE)
        y += line_h

    if footer:
        # tucked into the bottom-left, clear of the bottom-right figure
        ffont = ImageFont.truetype(font_path, 38)
        draw.text((margin_x, h - 98), footer, font=ffont, fill=(150, 150, 162),
                  stroke_width=3, stroke_fill=_FOOTER_STROKE)

    img.save(out_path)
    return out_path
