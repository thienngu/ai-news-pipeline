import html
import os
import time

import requests

from pipeline.config import FRAME_H, FRAME_W, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
from pipeline.utils import get_audio_duration
from topics import topic


def split_message(text: str, limit: int = 3900) -> list[str]:
    if len(text) <= limit:
        return [text]

    chunks = []
    current = ""
    for line in text.splitlines(keepends=True):
        if len(current) + len(line) > limit:
            if current:
                chunks.append(current.strip())
                current = ""
        if len(line) > limit:
            for i in range(0, len(line), limit):
                chunks.append(line[i : i + limit].strip())
        else:
            current += line

    if current.strip():
        chunks.append(current.strip())
    return chunks


def send_telegram_message(text: str, parse_mode: str | None = None) -> None:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        raise ValueError("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID environment variable.")

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    chunks = split_message(text)
    for chunk in chunks:
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": chunk,
            "disable_web_page_preview": True,
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        resp = requests.post(url, json=payload, timeout=30)
        resp.raise_for_status()
        time.sleep(0.5)
    print(f"[INFO] Telegram: sent text ({len(chunks)} message(s))")


def send_youtube_post_draft(title: str, source_url: str, comment: str = "", photo_credits: list[str] | None = None) -> None:
    """Gửi bản soạn sẵn tiêu đề / mô tả / tag / comment ghim để copy khi đăng YouTube (chạm vào khối chữ monospace là copy).
    photo_credits: dòng ghi nguồn ảnh mà giấy phép bắt buộc (ảnh Wikimedia Commons), nằm trong description."""
    credits = "".join(f"\n{c}" for c in photo_credits or [])
    description = f"{topic.YOUTUBE_DESCRIPTION_INTRO}\n\nSource: {source_url}{credits}\n\n{topic.YOUTUBE_HASHTAGS}"
    text = (
        "YouTube post (tap a block to copy)\n\n"
        f"TITLE\n<code>{html.escape(title)}</code>\n\n"
        f"DESCRIPTION\n<pre>{html.escape(description)}</pre>\n\n"
        f"TAGS\n<code>{html.escape(topic.YOUTUBE_TAGS)}</code>"
    )
    if comment:
        text += f"\n\nPINNED COMMENT\n<code>{html.escape(comment)}</code>"
    send_telegram_message(text, parse_mode="HTML")


def send_telegram_video(video_path: str, caption: str = "") -> None:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        raise ValueError("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID environment variable.")

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendVideo"
    t0 = time.perf_counter()
    with open(video_path, "rb") as vf:
        files = {"video": (os.path.basename(video_path), vf, "video/mp4")}
        # Thiếu kích thước thì Telegram từng dựng khung xem gần vuông, ép video dọc thấp xuống (file vẫn đúng 9:16)
        data = {
            "chat_id": TELEGRAM_CHAT_ID,
            "caption": caption[:1024],
            "supports_streaming": "true",
            "width": FRAME_W,
            "height": FRAME_H,
            "duration": round(get_audio_duration(video_path)),
        }
        resp = requests.post(url, data=data, files=files, timeout=180)
        resp.raise_for_status()
    size_mb = os.path.getsize(video_path) / (1024 * 1024)
    video = (resp.json().get("result") or {}).get("video") or {}
    print(
        f"[INFO] Telegram: sent video {os.path.basename(video_path)} ({size_mb:.1f} MB) in {time.perf_counter() - t0:.1f}s, "
        f"Telegram sees {video.get('width')}x{video.get('height')} {video.get('duration')}s"
    )
