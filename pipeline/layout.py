from PIL import Image

from pipeline.config import CANVAS_H, CANVAS_W, FRAME_H, FRAME_W, MAX_UPSCALE, MAX_ZOOM


def _use_full_frame(img_w: int, img_h: int) -> bool:
    """Phủ kín khung 9:16 chỉ khi không phải phóng ảnh quá MAX_UPSCALE (tránh nhòe)."""
    cover = max(CANVAS_W / img_w, CANVAS_H / img_h) * (1 + MAX_ZOOM)
    return cover <= MAX_UPSCALE


def _displayed_region(img: Image.Image) -> Image.Image:
    """Vùng ảnh thực sự lên hình: phần giữa 9:16 khi phủ kín khung, cả ảnh khi đặt trên nền mờ."""
    w, h = img.size
    if not _use_full_frame(w, h):
        return img
    crop_w = min(w, round(h * FRAME_W / FRAME_H))
    crop_h = min(h, round(w * FRAME_H / FRAME_W))
    left, top = (w - crop_w) // 2, (h - crop_h) // 2
    return img.crop((left, top, left + crop_w, top + crop_h))
