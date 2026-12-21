"""Lightweight JPEG preview generator with discreet watermark (Pillow only)."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

DEFAULT_WATERMARK_TEXT = "PRÉVIA"
DEFAULT_MAX_WIDTH = 1280
DEFAULT_JPEG_QUALITY = 82


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "arial.ttf",
        "DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/arial.ttf",
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def create_watermarked_preview(
    source_path: Path,
    dest_path: Path,
    *,
    watermark_text: str = DEFAULT_WATERMARK_TEXT,
    max_width: int = DEFAULT_MAX_WIDTH,
    jpeg_quality: int = DEFAULT_JPEG_QUALITY,
) -> Path:
    """Create a resized JPEG preview with a bottom-center badge and ~18% opacity protection."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    with Image.open(source_path) as img:
        rgba = img.convert("RGBA")

    width, height = rgba.size
    if width > max_width and width > 0:
        ratio = max_width / float(width)
        new_height = max(1, int(round(height * ratio)))
        rgba = rgba.resize((max_width, new_height), Image.Resampling.LANCZOS)
        width, height = rgba.size

    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # 1. Subtle low-opacity diagonal protection line (~18% opacity -> alpha 46)
    line_alpha = 46
    draw.line([(0, height), (width, 0)], fill=(255, 255, 255, line_alpha), width=1)
    draw.line([(0, height - 1), (width - 1, 0)], fill=(0, 0, 0, 26), width=1)

    # Subtle centered single-line ghost text (~18% opacity) so lighting & materials stay clear
    center_font = _load_font(max(16, int(min(width, height) * 0.042)))
    center_bbox = draw.textbbox((0, 0), watermark_text, font=center_font)
    cw = center_bbox[2] - center_bbox[0]
    ch = center_bbox[3] - center_bbox[1]
    cx = (width - cw) // 2
    cy = (height - ch) // 2
    draw.text((cx + 1, cy + 1), watermark_text, font=center_font, fill=(0, 0, 0, 32))
    draw.text((cx, cy), watermark_text, font=center_font, fill=(255, 255, 255, line_alpha))

    # 2. Small discreet semi-transparent badge centered along the bottom edge
    # (keeps bottom-right corner free for the V3 .preview__frame L-shaped framing marks)
    badge_font = _load_font(max(12, int(min(width, height) * 0.022)))
    badge_bbox = draw.textbbox((0, 0), watermark_text, font=badge_font)
    tw = badge_bbox[2] - badge_bbox[0]
    th = badge_bbox[3] - badge_bbox[1]

    pad_x = max(10, int(th * 0.75))
    pad_y = max(5, int(th * 0.42))
    margin = max(12, int(min(width, height) * 0.025))

    box_w = tw + pad_x * 2
    box_h = th + pad_y * 2
    x0 = max(0, (width - box_w) // 2)
    x1 = min(width, x0 + box_w)
    y1 = height - margin
    y0 = max(0, y1 - box_h)

    draw.rounded_rectangle(
        [(x0, y0), (x1, y1)],
        radius=4,
        fill=(13, 19, 33, 150),
        outline=(255, 255, 255, 55),
        width=1,
    )
    draw.text(
        (x0 + pad_x - badge_bbox[0], y0 + pad_y - badge_bbox[1]),
        watermark_text,
        font=badge_font,
        fill=(241, 245, 249, 210),
    )

    composited = Image.alpha_composite(rgba, overlay).convert("RGB")
    composited.save(dest_path, format="JPEG", quality=jpeg_quality, optimize=True)
    return dest_path
