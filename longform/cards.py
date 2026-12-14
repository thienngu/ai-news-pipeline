import os
import re

from PIL import Image, ImageDraw, ImageFont

W, H = 1920, 1080
BG_TOP, BG_BOTTOM = (15, 23, 42), (23, 37, 84)
ACCENT = (56, 189, 248)
YELLOW = (250, 204, 21)
WHITE = (248, 250, 252)
MUTED = (148, 163, 184)
LEFT = 160
TEXT_W = W - LEFT - 160
# Phụ đề nằm ở đáy khung (~150px cuối): nội dung thẻ và dòng nguồn phải kết thúc trước SOURCE_Y + 40
CONTENT_TOP, CONTENT_BOTTOM = 130, 800
SOURCE_Y = 850

# Font Linux trên GitHub Actions; font Windows chỉ để xem thử thẻ ở máy local
FONT_PATHS = {
    True: [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
    ],
    False: [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "C:/Windows/Fonts/arial.ttf",
    ],
}


def _font(size: int, bold: bool = True):
    for fp in FONT_PATHS[bold]:
        if os.path.exists(fp):
            return ImageFont.truetype(fp, size)
    raise RuntimeError("No TrueType font found for long-form cards")


def _background() -> Image.Image:
    img = Image.new("RGB", (W, H), BG_TOP)
    draw = ImageDraw.Draw(img)
    for y in range(H):
        t = y / (H - 1)
        draw.line([(0, y), (W, y)], fill=tuple(int(a * (1 - t) + b * t) for a, b in zip(BG_TOP, BG_BOTTOM)))
    return img


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_w: int) -> list[str]:
    lines: list[str] = []
    cur = ""
    for word in re.sub(r"\s+", " ", text).strip().split():
        test = f"{cur} {word}".strip()
        if cur and draw.textlength(test, font=font) > max_w:
            lines.append(cur)
            cur = word
        else:
            cur = test
    return lines + [cur] if cur else lines


def _fit(draw, text: str, sizes: tuple[int, ...], max_lines: int, max_w: int = TEXT_W, bold: bool = True):
    """Cỡ chữ lớn nhất mà text vừa max_lines dòng; không cắt chữ (cắt làm đổi nghĩa câu trích)."""
    for size in sizes:
        font = _font(size, bold)
        lines = _wrap(draw, text, font, max_w)
        if len(lines) <= max_lines:
            return font, lines, size
    return font, lines, size


def _draw_block(draw, lines: list[str], font, size: int, x: int, y: int, fill, gap: float = 0.28) -> int:
    for line in lines:
        draw.text((x, y), line, font=font, fill=fill)
        y += int(size * (1 + gap))
    return y


def _block_height(n_lines: int, size: int, gap: float = 0.28) -> int:
    return int(n_lines * size * (1 + gap))


def _draw_source(draw, source: str) -> None:
    if source:
        font = _font(30, bold=False)
        draw.text((LEFT, SOURCE_Y), f"Source: {source}", font=font, fill=MUTED)


def render_card(kind: str, args: list[str], out_png: str) -> None:
    """Thẻ 1920x1080 cho cảnh number / compare / quote / text / title (tham số xem longform/episode.py)."""
    img = _background()
    draw = ImageDraw.Draw(img)
    draw.rectangle([LEFT - 60, CONTENT_TOP, LEFT - 48, CONTENT_BOTTOM], fill=ACCENT)

    if kind == "number":
        value, label, source = args
        v_font, v_lines, v_size = _fit(draw, value, (220, 180, 150), 1)
        l_font, l_lines, l_size = _fit(draw, label, (60, 54, 48), 3)
        total = _block_height(1, v_size, 0.1) + 30 + _block_height(len(l_lines), l_size)
        y = CONTENT_TOP + (CONTENT_BOTTOM - CONTENT_TOP - total) // 2
        y = _draw_block(draw, v_lines, v_font, v_size, LEFT, y, YELLOW, 0.1) + 30
        _draw_block(draw, l_lines, l_font, l_size, LEFT, y, WHITE)
    elif kind == "compare":
        v1, l1, v2, l2, source = args
        col_w = (TEXT_W - 120) // 2
        blocks = []
        for value, label, color in ((v1, l1, YELLOW), (v2, l2, ACCENT)):
            v_font, v_lines, v_size = _fit(draw, value, (160, 130, 110), 1, col_w)
            l_font, l_lines, l_size = _fit(draw, label, (48, 42, 38), 4, col_w)
            blocks.append((v_font, v_lines, v_size, l_font, l_lines, l_size, color))
        total = max(_block_height(1, b[2], 0.1) + 24 + _block_height(len(b[4]), b[5]) for b in blocks)
        y0 = CONTENT_TOP + (CONTENT_BOTTOM - CONTENT_TOP - total) // 2
        for col, (v_font, v_lines, v_size, l_font, l_lines, l_size, color) in enumerate(blocks):
            x = LEFT + col * (col_w + 120)
            y = _draw_block(draw, v_lines, v_font, v_size, x, y0, color, 0.1) + 24
            _draw_block(draw, l_lines, l_font, l_size, x, y, WHITE)
        draw.line([(LEFT + col_w + 60, y0), (LEFT + col_w + 60, y0 + total)], fill=MUTED, width=3)
    elif kind == "quote":
        quote, speaker, source = args
        q_font, q_lines, q_size = _fit(draw, f"\u201c{quote}\u201d", (72, 64, 56, 50, 44), 5)
        s_font = _font(44, bold=False)
        total = _block_height(len(q_lines), q_size) + 40 + 44
        y = CONTENT_TOP + (CONTENT_BOTTOM - CONTENT_TOP - total) // 2
        y = _draw_block(draw, q_lines, q_font, q_size, LEFT, y, WHITE) + 40
        draw.text((LEFT, y), f"\u2014 {speaker}", font=s_font, fill=ACCENT)
    elif kind in ("text", "title"):
        main, sub = args[0], args[1]
        source = args[2] if kind == "text" else ""
        m_font, m_lines, m_size = _fit(draw, main, (96, 84, 72, 64, 56), 3 if kind == "title" else 4)
        s_font, s_lines, s_size = _fit(draw, sub, (48, 42, 38), 2, bold=False)
        total = _block_height(len(m_lines), m_size) + 36 + _block_height(len(s_lines), s_size)
        y = CONTENT_TOP + (CONTENT_BOTTOM - CONTENT_TOP - total) // 2
        y = _draw_block(draw, m_lines, m_font, m_size, LEFT, y, YELLOW if kind == "title" else WHITE) + 36
        _draw_block(draw, s_lines, s_font, s_size, LEFT, y, ACCENT)
    else:
        raise ValueError(f"Unknown card kind: {kind}")

    _draw_source(draw, source)
    img.save(out_png, "PNG")
