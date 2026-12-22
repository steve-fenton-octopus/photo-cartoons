#!/usr/bin/env python3
"""Build a vertical photo comic strip from a JSON spec.

Usage: .venv/bin/python scripts/make_strip.py strips/seat-belts/strip.json

Spec:
{
  "output": "strips/seat-belts/portrait.png",
  "width": 1080, "height": 1920, "gutter": 10,      # optional
  "panels": [
    {
      "image": "photo-library/archive/bob/bob-arms-raised.png",
      "caption": "When cars got faster...",
      "focus": 0.45,   # optional: vertical centre of the crop, 0 = top, 1 = bottom
      "focus_x": 0.5,  # optional: horizontal centre of the crop
      "zoom": 1.0,     # optional: >1 crops in tighter
      "patches": [     # optional: cover UI overlays with the same region of a clean shot
        {"from": "photo-library/archive/bob/bob-smile.png", "box": [2550, 190, 3600, 410]}
      ]
    }
  ]
}
"""
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
FONT_PATH = "/Library/Fonts/Inter-VariableFont_opsz,wght.ttf"
FONT_FALLBACK = "/Library/Fonts/Inter-VariableFont_opsz%2Cwght.ttf"


def load_font(size):
    for path in (FONT_PATH, FONT_FALLBACK):
        if Path(path).exists():
            font = ImageFont.truetype(path, size)
            try:
                font.set_variation_by_axes([32, 700])  # opsz, wght
            except Exception:
                font.set_variation_by_name("Bold")
            return font
    return ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial Bold.ttf", size)


def trim_dark_border(img, threshold=24):
    """Remove the dark frame that screenshots of the player tend to have."""
    mask = img.convert("L").point(lambda p: 255 if p > threshold else 0)
    box = mask.getbbox()
    return img.crop(box) if box else img


def crop_panel(img, w, h, focus=0.45, focus_x=0.5, zoom=1.0):
    scale = max(w / img.width, h / img.height) * zoom
    img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
    cx, cy = img.width * focus_x, img.height * focus
    left = min(max(cx - w / 2, 0), img.width - w)
    top = min(max(cy - h / 2, 0), img.height - h)
    return img.crop((round(left), round(top), round(left) + w, round(top) + h))


def wrap(draw, text, font, max_width):
    """Greedy wrap, then shrink the width while the line count holds, so lines balance."""
    lines = greedy_wrap(draw, text, font, max_width)
    lo, hi = 0, max_width
    while hi - lo > 4:
        mid = (lo + hi) / 2
        if len(greedy_wrap(draw, text, font, mid)) == len(lines):
            hi = mid
        else:
            lo = mid
    return greedy_wrap(draw, text, font, hi)


def greedy_wrap(draw, text, font, max_width):
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=font) <= max_width:
            line = trial
        else:
            if line:
                lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def draw_caption(panel, text, font_size=40, margin_bottom=30, max_width_ratio=0.86):
    font = load_font(font_size)
    measure = ImageDraw.Draw(panel)
    lines = wrap(measure, text, font, panel.width * max_width_ratio)
    line_h = round(font_size * 1.18)
    block_h = line_h * len(lines)
    top = panel.height - margin_bottom - block_h

    shadow = Image.new("RGBA", panel.size, (0, 0, 0, 0))
    text_layer = Image.new("RGBA", panel.size, (0, 0, 0, 0))
    sd, td = ImageDraw.Draw(shadow), ImageDraw.Draw(text_layer)
    for i, line in enumerate(lines):
        x = (panel.width - measure.textlength(line, font=font)) / 2
        y = top + i * line_h
        sd.text((x + 2, y + 3), line, font=font, fill=(0, 0, 0, 230))
        td.text((x, y), line, font=font, fill=(255, 255, 255, 255))
    shadow = shadow.filter(ImageFilter.GaussianBlur(4))
    out = Image.alpha_composite(panel.convert("RGBA"), shadow)
    out = Image.alpha_composite(out, shadow)  # double up for a denser halo
    return Image.alpha_composite(out, text_layer).convert("RGB")


def load_panel_image(p):
    img = Image.open(ROOT / p["image"]).convert("RGB")
    for patch in p.get("patches", []):
        box = tuple(patch["box"])
        img.paste(Image.open(ROOT / patch["from"]).convert("RGB").crop(box), box[:2])
    return trim_dark_border(img)


def render(panels, out_path, width=1080, height=1920, columns=1, gutter=10, font_size=40, name=None):
    n = len(panels)
    rows = -(-n // columns)
    cell_w = (width - gutter * (columns - 1)) // columns
    cell_h = (height - gutter * (rows - 1)) // rows

    strip = Image.new("RGB", (width, height), "black")
    for i, p in enumerate(panels):
        p = {**p, **p.get(name, {})} if name else p  # per-variant overrides
        col, row = i % columns, i // columns
        x = col * (cell_w + gutter)
        y = row * (cell_h + gutter)
        w = cell_w if col < columns - 1 else width - x
        h = cell_h if row < rows - 1 else height - y
        panel = crop_panel(load_panel_image(p), w, h, p.get("focus", 0.45), p.get("focus_x", 0.5), p.get("zoom", 1.0))
        if p.get("caption"):
            panel = draw_caption(panel, p["caption"], p.get("font_size", font_size),
                                 margin_bottom=round(font_size * 0.75), max_width_ratio=0.88)
        strip.paste(panel, (x, y))

    out = ROOT / out_path
    out.parent.mkdir(parents=True, exist_ok=True)
    strip.save(out)
    print(out)


def build(spec_path):
    """Render the main layout, plus any "variants" (e.g. a 2x2 square).

    Each variant can set: name, output, width, height, columns, gutter, font_size.
    A panel can carry overrides for a variant under that variant's name,
    e.g. "square": {"focus_x": 0.4, "zoom": 1.2}.
    """
    spec = json.loads(Path(spec_path).read_text())
    keys = ("width", "height", "columns", "gutter", "font_size")
    base = {k: spec[k] for k in keys if k in spec}
    render(spec["panels"], spec["output"], **base)
    for v in spec.get("variants", []):
        opts = {**base, **{k: v[k] for k in keys if k in v}}
        render(spec["panels"], v["output"], name=v.get("name"), **opts)


if __name__ == "__main__":
    for path in sys.argv[1:]:
        build(path)
