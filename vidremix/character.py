"""Rasterize the talking-head commentary character from a bundled SVG.

The outro card shows an illustrated character that lip-syncs to the narration.
The artwork lives as an SVG (`assets/talking_head.svg`); to animate the mouth
we swap the SVG's `<g id="mouth">` group for one of a few open/closed variants
and rasterize each with cairosvg. Rasterized variants are cached so the SVG is
rendered once per (shape, width) per run.
"""

import io
from functools import lru_cache
from pathlib import Path

import cairosvg
from PIL import Image

_ASSET = Path(__file__).parent / "assets" / "talking_head.svg"

# Open-mouth half-height, per mouth-shape index 0..3 (0 = closed smile). The
# four entries match the four shapes render._MOUTH_LEVELS (3 boundaries) selects.
MOUTH_OPEN = [0, 8, 14, 20]


@lru_cache(maxsize=1)
def _base_svg() -> str:
    return _ASSET.read_text(encoding="utf-8")


def _mouth_group(shape: int) -> str:
    """Inner SVG for the `<g id="mouth">` group at the given openness.

    Shape 0 is a calm closed smile; 1..3 are progressively wider open mouths,
    drawn as a dark oval that reads clearly on the figure's white face.
    """
    ry = MOUTH_OPEN[shape]
    if ry == 0:
        return ('<path d="M 318 509 Q 340 522 362 509" fill="none" '
                'stroke="#1A1A1A" stroke-width="5" stroke-linecap="round"/>')
    return f'<ellipse cx="340" cy="514" rx="20" ry="{ry}" fill="#1A1A1A"/>'


def _variant_svg(shape: int) -> str:
    """The base SVG with its mouth group replaced for the given shape."""
    svg = _base_svg()
    i = svg.index('<g id="mouth"')
    j = svg.index("</g>", i) + len("</g>")
    return f'{svg[:i]}<g id="mouth">{_mouth_group(shape)}</g>{svg[j:]}'


@lru_cache(maxsize=None)
def character_image(shape: int, width: int) -> Image.Image:
    """Return the character rasterized to `width` px, with mouth `shape` 0..3.

    The result is RGBA with a transparent background. Cached per (shape, width).
    """
    png = cairosvg.svg2png(
        bytestring=_variant_svg(shape).encode("utf-8"),
        output_width=width,
    )
    return Image.open(io.BytesIO(png)).convert("RGBA")
