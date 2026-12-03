import os
import subprocess

from PIL import Image

from pipeline.config import CANVAS_H, CANVAS_W, FRAME_H, FRAME_W, MAX_UPSCALE, MAX_ZOOM
from pipeline.layout import _use_full_frame


def render_image_segment(
    src_path: str,
    seg_dur: float,
    out_mp4: str,
    mode: int = 0,
    card_png: str | None = None,
    show_header: bool = True,
) -> None:
    """Render 1 phân cảnh 1080x1920 với chuyển động pan/zoom mượt, không đứng hình."""
    w, h = FRAME_W, FRAME_H
    # Canvas lớn hơn khung 1080x1920 để lia/zoom thoải mái mà không lộ viền
    can_w, can_h = CANVAS_W, CANVAS_H
    max_x = can_w - w
    max_y = can_h - h
    frames = max(int(round(seg_dur * 30)), 1)
    denom = max(frames - 1, 1)
    with Image.open(src_path) as im:
        img_w, img_h = im.size

    motion_idx = mode % 4
    if motion_idx == 0:
        # Lia chậm từ trái sang phải + zoom nhẹ dần vào
        x_expr = f"({max_x})*n/{denom}"
        y_expr = f"{int(max_y * 0.30)}"
        zoom_expr = f"1.00+{MAX_ZOOM}*n/{denom}"
    elif motion_idx == 1:
        # Lia chậm từ phải sang trái + zoom nhẹ dần vào
        x_expr = f"({max_x})*(1-n/{denom})"
        y_expr = f"{int(max_y * 0.45)}"
        zoom_expr = f"1.00+{MAX_ZOOM}*n/{denom}"
    elif motion_idx == 2:
        # Lia chéo nhẹ từ trên-trái xuống dưới-phải + zoom nhẹ ra
        x_expr = f"({max_x})*n/{denom}"
        y_expr = f"({max_y})*(0.25+0.25*n/{denom})"
        zoom_expr = f"{1 + MAX_ZOOM}-{MAX_ZOOM}*n/{denom}"
    else:
        # Lia chéo ngược từ dưới-phải lên trên-trái + zoom nhẹ vào
        x_expr = f"({max_x})*(1-n/{denom})"
        y_expr = f"({max_y})*(0.50-0.25*n/{denom})"
        zoom_expr = f"1.00+{MAX_ZOOM}*n/{denom}"

    zoom_chain = f"scale='iw*({zoom_expr})':'ih*({zoom_expr})':eval=frame:flags=lanczos"
    if _use_full_frame(img_w, img_h):
        # Phủ kín khung: canh giữa ảnh trước, rồi mới lia trong biên canvas
        bg_chain = (
            f"[0:v]scale={can_w}:{can_h}:force_original_aspect_ratio=increase,"
            f"crop={can_w}:{can_h},"
            f"crop={w}:{h}:x='{x_expr}':y='{y_expr}',"
            f"{zoom_chain},"
            f"crop={w}:{h}:x='(iw-{w})/2':y='(ih-{h})/2',setsar=1"
        )
    else:
        # Ảnh nhỏ/ngang: phóng tối đa MAX_UPSCALE cho khỏi nhòe, đặt giữa nền mờ
        fit = min(w / img_w, h / img_h, MAX_UPSCALE)
        fg_w = max(int(img_w * fit) // 2 * 2, 2)
        fg_h = max(int(img_h * fit) // 2 * 2, 2)
        # Nền mờ tối đi (x0.4) để ảnh nền trắng (biểu đồ, screenshot) không thành khung trắng trơn
        bg_chain = (
            f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h},boxblur=24:4,colorchannelmixer=rr=0.4:gg=0.4:bb=0.4[bg];"
            f"[0:v]scale={fg_w}:{fg_h}:flags=lanczos,{zoom_chain}[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2:shortest=1,setsar=1"
        )

    if show_header and card_png and os.path.exists(card_png):
        # Card đặt ở phần trên (15% chiều cao, dưới các nút của YouTube) chứ không giữa khung: ảnh mở đầu thường có
        # logo/thiết bị ở giữa, card giữa khung từng che mất logo Google trên màn hình điện thoại
        vf = f"{bg_chain}[base];[1:v]scale=960:-1[hdr];[base][hdr]overlay=(W-w)/2:H*0.15[vout]"
        cmd = [
            "ffmpeg",
            "-y",
            "-loop",
            "1",
            "-i",
            src_path,
            "-loop",
            "1",
            "-i",
            card_png,
            "-filter_complex",
            vf,
            "-map",
            "[vout]",
            "-t",
            f"{seg_dur:.3f}",
            "-r",
            "30",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "22",
            "-pix_fmt",
            "yuv420p",
            out_mp4,
        ]
    else:
        vf = f"{bg_chain}[vout]"
        cmd = [
            "ffmpeg",
            "-y",
            "-loop",
            "1",
            "-i",
            src_path,
            "-filter_complex",
            vf,
            "-map",
            "[vout]",
            "-t",
            f"{seg_dur:.3f}",
            "-r",
            "30",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "22",
            "-pix_fmt",
            "yuv420p",
            out_mp4,
        ]

    subprocess.run(cmd, check=True)
