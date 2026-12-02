import os
import re

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from pipeline.config import CANVAS_H, CANVAS_W
from pipeline.subtitles import _is_highlight_word


def _load_font(size: int, bold: bool = True):
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        ]
    )
    for fp in candidates:
        if os.path.exists(fp):
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _wrap_text_lines(draw: ImageDraw.ImageDraw, text: str, font, max_w: int, max_lines: int = 2) -> list[str]:
    clean = re.sub(r"\s+", " ", text).strip()
    words = clean.split()
    if not words:
        return []
    lines: list[str] = []
    cur = ""
    for w in words:
        test = f"{cur} {w}".strip()
        bbox = draw.textbbox((0, 0), test, font=font)
        if bbox[2] - bbox[0] <= max_w:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = w
            if len(lines) == max_lines:
                break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    return lines


def create_headline_card(title_text: str, out_png: str) -> None:
    """Card tiêu đề lớn rộng 960px đặt giữa khung ở 2 shot đầu (hook): chữ 72-80px, số/từ khóa tô vàng như card key fact."""
    width, pad_x, pad_y = 960, 44, 40
    measure = ImageDraw.Draw(Image.new("RGBA", (width, 10)))

    # Luôn hiện đủ tiêu đề (cắt chữ làm đổi nghĩa: "College Board Says AI Helped"); dài thì thu nhỏ chữ cho vừa 3 dòng,
    # nhỏ nhất vẫn không vừa thì cho 4 dòng
    title = re.sub(r"\s+", " ", title_text).strip()
    for size in (80, 76, 72, 64, 56):
        font = _load_font(size, bold=True)
        lines = _wrap_text_lines(measure, title, font, max_w=width - pad_x * 2, max_lines=5)
        if len(lines) <= 3:
            break
    lines = lines[:4]

    line_height = size + 18
    height = pad_y * 2 + len(lines) * line_height
    card = Image.new("RGBA", (width, height), (15, 23, 42, 215))
    draw = ImageDraw.Draw(card)
    draw.rectangle([0, 0, 12, height], fill=(56, 189, 248, 255))

    for idx_line, line in enumerate(lines):
        x = pad_x
        for word in line.split():
            color = (255, 255, 0, 255) if _is_highlight_word(word) else (248, 250, 252, 255)
            draw.text((x, pad_y + idx_line * line_height), word, font=font, fill=color)
            x += draw.textlength(f"{word} ", font=font)

    card.save(out_png, "PNG")


def create_fact_card(fact_text: str, out_jpg: str, bg_path: str | None = None) -> None:
    """Card chữ key fact cỡ canvas: nền ảnh mờ tối, chữ lớn, số/từ khóa tô vàng giống phụ đề."""
    w, h = CANVAS_W, CANVAS_H
    bg = None
    if bg_path and os.path.exists(bg_path):
        try:
            with Image.open(bg_path) as im:
                src = im.convert("RGB")
            scale = max(w / src.width, h / src.height)
            src = src.resize((max(int(src.width * scale), w), max(int(src.height * scale), h)))
            left, top = (src.width - w) // 2, (src.height - h) // 2
            bg = src.crop((left, top, left + w, top + h))
        except Exception:
            bg = None
    if bg is None:
        bg = Image.new("RGB", (w, h), (15, 23, 42))
    bg = ImageEnhance.Brightness(bg.filter(ImageFilter.GaussianBlur(radius=30))).enhance(0.35)
    draw = ImageDraw.Draw(bg)

    # Chữ nằm trong vùng giữa an toàn, không bị mất khi lia/zoom; dài thì thu nhỏ chữ cho vừa 4 dòng, không cắt chữ
    # (trước đây cắt mất chữ cuối: "Gray Swan is tracking seventeen benchmarks in")
    text_x, bar_x = 170, 140
    for size in (84, 76, 68, 60):
        font = _load_font(size, bold=True)
        lines = _wrap_text_lines(draw, fact_text, font, max_w=w - text_x - bar_x, max_lines=5)
        if len(lines) <= 4:
            break
    line_h = size + 26
    block_h = len(lines) * line_h
    y0 = (h - block_h) // 2
    draw.rectangle([bar_x, y0 - 10, bar_x + 12, y0 + block_h], fill=(56, 189, 248))
    for idx_line, line in enumerate(lines):
        x = text_x
        for word in line.split():
            color = (255, 255, 0) if _is_highlight_word(word) else (248, 250, 252)
            draw.text((x, y0 + idx_line * line_h), word, font=font, fill=color)
            x += draw.textlength(f"{word} ", font=font)

    bg.save(out_jpg, "JPEG", quality=92)


def create_styled_bg_image(out_jpg: str, variant: int = 0) -> None:
    w, h = 1280, 720
    palettes = [
        ((15, 23, 42), (30, 58, 138), (56, 189, 248)),
        ((17, 24, 39), (19, 78, 74), (45, 212, 191)),
        ((24, 24, 27), (67, 56, 202), (167, 139, 250)),
    ]
    c0, c1, accent = palettes[variant % len(palettes)]
    img = Image.new("RGB", (w, h), c0)
    draw = ImageDraw.Draw(img)
    for y in range(h):
        t = y / max(h - 1, 1)
        r = int(c0[0] * (1 - t) + c1[0] * t)
        g = int(c0[1] * (1 - t) + c1[1] * t)
        b = int(c0[2] * (1 - t) + c1[2] * t)
        draw.line([(0, y), (w, y)], fill=(r, g, b))
    draw.ellipse([w - 360, -120, w + 120, 360], fill=accent)
    img = img.filter(ImageFilter.GaussianBlur(radius=18))
    img.save(out_jpg, "JPEG", quality=90)
