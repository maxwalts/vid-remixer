"""Render caption and outro-card PNGs with Pillow."""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import config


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


# Primitive mouth shapes, indexed 0..N. Index 0 is the closed mouth (drawn as
# a line); the rest are progressively more open ovals as (half_w, half_h).
# Cycling through these across frames makes the figure look like it speaks.
MOUTH_SHAPES: list[tuple[int, int]] = [(52, 0), (32, 32), (46, 42), (62, 54)]


def _draw_speaker(draw: ImageDraw.ImageDraw, w: int, h: int,
                  mouth_shape: int) -> None:
    """Draw a large line-art stick figure in the bottom-left corner.

    The figure's bounding box is roughly a sixth of the frame. `mouth_shape`
    selects one of a few primitive mouth shapes (0 = closed); varying it across
    frames makes the figure look like it is speaking the commentary.
    """
    line = (244, 244, 248)      # same off-white as the commentary text
    lw = 13

    head_r = 108
    cx = 290                                  # figure centered near left edge
    fig_top = h - 64 - 796                    # 796 = head + torso + legs
    head_cy = fig_top + head_r

    # head
    draw.ellipse([cx - head_r, fig_top, cx + head_r, fig_top + 2 * head_r],
                 outline=line, width=lw)
    # eyes
    for ex in (cx - 42, cx + 42):
        draw.ellipse([ex - 13, head_cy - 45, ex + 13, head_cy - 19], fill=line)
    # mouth — the animated part
    mx, my = cx, head_cy + 44
    hw, hh = MOUTH_SHAPES[mouth_shape]
    if hh == 0:
        draw.line([mx - hw, my, mx + hw, my], fill=line, width=lw)
    else:
        draw.ellipse([mx - hw, my - hh, mx + hw, my + hh], fill=line)

    # body, arms, legs
    neck = fig_top + 2 * head_r
    shoulder = neck + 60
    hip = neck + 280
    draw.line([cx, neck, cx, hip], fill=line, width=lw)
    draw.line([cx, shoulder, cx - 205, shoulder + 150], fill=line, width=lw)
    draw.line([cx, shoulder, cx + 205, shoulder + 150], fill=line, width=lw)
    draw.line([cx, hip, cx - 140, hip + 300], fill=line, width=lw)
    draw.line([cx, hip, cx + 140, hip + 300], fill=line, width=lw)


def render_outro_card(commentary: str, font_path: str, out_path: Path,
                      footer: str | None = None, with_figure: bool = False,
                      mouth_shape: int = 0, font_size: int = 60) -> Path:
    """Render a full-frame outro card carrying the additive commentary.

    `commentary` is whatever text the card should show — the whole commentary,
    or just the few words currently being narrated. When `with_figure` is set,
    a stick figure is drawn bottom-left; `mouth_shape` picks its mouth shape so
    successive frames animate speech.
    """
    w, h = config.WIDTH, config.HEIGHT
    img = Image.new("RGB", (w, h), (18, 18, 24))
    draw = ImageDraw.Draw(img)

    font = ImageFont.truetype(font_path, font_size)
    max_text_w = w - 2 * 110
    lines = _wrap(draw, commentary, font, max_text_w)

    ascent, descent = font.getmetrics()
    line_h = ascent + descent + 22
    block_h = line_h * len(lines)
    # sit the text in the upper-middle so the large figure owns the lower-left
    y = max(190, int(h * 0.34) - block_h // 2)

    # accent bar above the text
    draw.rectangle([w // 2 - 70, y - 60, w // 2 + 70, y - 50],
                   fill=(96, 132, 255))

    for line in lines:
        lw = draw.textlength(line, font=font)
        draw.text(((w - lw) / 2, y), line, font=font, fill=(244, 244, 248))
        y += line_h

    if footer:
        ffont = ImageFont.truetype(font_path, 40)
        fw = draw.textlength(footer, font=ffont)
        draw.text(((w - fw) / 2, h - 170), footer, font=ffont,
                  fill=(150, 150, 162))

    if with_figure:
        _draw_speaker(draw, w, h, mouth_shape)

    img.save(out_path)
    return out_path
