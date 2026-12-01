import os
import time

import requests

from pipeline.config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID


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


def send_telegram_message(text: str) -> None:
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
        resp = requests.post(url, json=payload, timeout=30)
        resp.raise_for_status()
        time.sleep(0.5)
    print(f"[INFO] Telegram: sent script text ({len(chunks)} message(s))")


def send_telegram_video(video_path: str, caption: str = "") -> None:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        raise ValueError("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID environment variable.")

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendVideo"
    t0 = time.perf_counter()
    with open(video_path, "rb") as vf:
        files = {"video": (os.path.basename(video_path), vf, "video/mp4")}
        data = {
            "chat_id": TELEGRAM_CHAT_ID,
            "caption": caption[:1024],
            "supports_streaming": "true",
        }
        resp = requests.post(url, data=data, files=files, timeout=180)
        resp.raise_for_status()
    size_mb = os.path.getsize(video_path) / (1024 * 1024)
    print(f"[INFO] Telegram: sent video {os.path.basename(video_path)} ({size_mb:.1f} MB) in {time.perf_counter() - t0:.1f}s")
