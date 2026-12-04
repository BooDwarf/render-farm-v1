"""Lightweight JPEG preview generator with watermark (Pillow only, no app dependencies)."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

DEFAULT_WATERMARK_TEXT = "PRÉVIA • RENDER FARM"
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
    """Create a resized JPEG copy with semi-transparent tiled diagonal watermark."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    with Image.open(source_path) as img:
        rgba = img.convert("RGBA")

    width, height = rgba.size
    if width > max_width and width > 0:
        ratio = max_width / float(width)
        new_height = max(1, int(round(height * ratio)))
        rgba = rgba.resize((max_width, new_height), Image.Resampling.LANCZOS)
        width, height = rgba.size

    # Build diagonal watermark overlay
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    font_size = max(18, int(min(width, height) * 0.055))
    font = _load_font(font_size)

    tile_w = max(240, int(width * 0.48))
    tile_h = max(120, int(height * 0.28))
    stamp = Image.new("RGBA", (tile_w, tile_h), (0, 0, 0, 0))
    stamp_draw = ImageDraw.Draw(stamp)

    bbox = stamp_draw.textbbox((0, 0), watermark_text, font=font)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]
    tx = max(0, (tile_w - text_w) // 2)
    ty = max(0, (tile_h - text_h) // 2)

    # Subtle dark shadow + translucent white text for visibility on bright and dark scenes
    stamp_draw.text((tx + 2, ty + 2), watermark_text, font=font, fill=(0, 0, 0, 90))
    stamp_draw.text((tx, ty), watermark_text, font=font, fill=(255, 255, 255, 115))
    rotated_stamp = stamp.rotate(28, expand=True, resample=Image.Resampling.BICUBIC)

    step_x = max(160, int(rotated_stamp.width * 0.85))
    step_y = max(120, int(rotated_stamp.height * 0.85))
    for y in range(-rotated_stamp.height // 2, height + rotated_stamp.height, step_y):
        for x in range(-rotated_stamp.width // 2, width + rotated_stamp.width, step_x):
            overlay.alpha_composite(rotated_stamp, dest=(x, y))

    # Bottom translucent strip
    banner_h = max(28, int(height * 0.06))
    banner_draw = ImageDraw.Draw(overlay)
    banner_draw.rectangle(
        [(0, height - banner_h), (width, height)],
        fill=(0, 0, 0, 120),
    )
    banner_font = _load_font(max(13, int(banner_h * 0.52)))
    banner_text = f"{watermark_text} • Imagem protegida para aprovação"
    b_box = banner_draw.textbbox((0, 0), banner_text, font=banner_font)
    bx = max(8, (width - (b_box[2] - b_box[0])) // 2)
    by = height - banner_h + max(2, (banner_h - (b_box[3] - b_box[1])) // 2)
    banner_draw.text((bx, by), banner_text, font=banner_font, fill=(255, 255, 255, 210))

    composited = Image.alpha_composite(rgba, overlay).convert("RGB")
    composited.save(dest_path, format="JPEG", quality=jpeg_quality, optimize=True)
    return dest_path
