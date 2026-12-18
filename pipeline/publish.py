import datetime
import html
import os
import re
import time

import requests

from pipeline.config import (
    FRAME_H,
    FRAME_W,
    TELEGRAM_BOT_TOKEN,
    TELEGRAM_CHAT_ID,
    YOUTUBE_CLIENT_ID,
    YOUTUBE_CLIENT_SECRET,
    YOUTUBE_REFRESH_TOKEN,
)
from pipeline.utils import get_audio_duration
from topics import topic

YOUTUBE_API = "https://www.googleapis.com/youtube/v3"
# Science & Technology
YOUTUBE_CATEGORY_ID = "28"
# Trường status sửa được: videos.update xóa trường nào không gửi lên nên phải gửi lại giá trị cũ
YOUTUBE_STATUS_FIELDS = ("license", "embeddable", "publicStatsViewable", "selfDeclaredMadeForKids", "containsSyntheticMedia")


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


def youtube_description(source_url: str, photo_credits: list[str] | None = None) -> str:
    """photo_credits: dòng ghi nguồn ảnh mà giấy phép bắt buộc (ảnh Wikimedia Commons)."""
    credits = "".join(f"\n{c}" for c in photo_credits or [])
    return f"{topic.YOUTUBE_DESCRIPTION_INTRO}\n\nSource: {source_url}{credits}\n\n{topic.YOUTUBE_HASHTAGS}"


def send_comment_draft(comment: str) -> None:
    """Comment ghim thành tin riêng ngay dưới video: cả tin chỉ có 1 khối chữ, chạm hay nhấn giữ để copy đều ra đúng comment."""
    send_telegram_message(f"<code>{html.escape(comment)}</code>", parse_mode="HTML")


def send_youtube_post_draft(title: str, source_url: str, photo_credits: list[str] | None = None) -> None:
    """Gửi bản soạn sẵn tiêu đề / mô tả / tag để copy khi đăng YouTube (chạm vào khối chữ monospace là copy)."""
    description = youtube_description(source_url, photo_credits)
    text = (
        "YouTube post (tap a block to copy)\n\n"
        f"TITLE\n<code>{html.escape(title)}</code>\n\n"
        f"DESCRIPTION\n<pre>{html.escape(description)}</pre>\n\n"
        f"TAGS\n<code>{html.escape(topic.YOUTUBE_TAGS)}</code>"
    )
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


def youtube_enabled() -> bool:
    return bool(YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET and YOUTUBE_REFRESH_TOKEN)


def _check_response(resp: requests.Response, what: str) -> requests.Response:
    # Lỗi của Google nằm trong body (invalid_grant, quotaExceeded...), raise_for_status chỉ báo mã HTTP
    if not resp.ok:
        raise RuntimeError(f"{what} failed: HTTP {resp.status_code} {resp.text[:500]}")
    return resp


def _youtube_headers() -> dict:
    resp = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": YOUTUBE_CLIENT_ID,
            "client_secret": YOUTUBE_CLIENT_SECRET,
            "refresh_token": YOUTUBE_REFRESH_TOKEN,
            "grant_type": "refresh_token",
        },
        timeout=30,
    )
    token = _check_response(resp, "YouTube token refresh").json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def upload_youtube_private(video_path: str, title: str, description: str) -> str:
    """Upload video ở chế độ private (chưa ai xem được); review xong mới hẹn giờ đăng bằng pipeline.schedule_youtube.
    Trả về mã video YouTube."""
    headers = _youtube_headers()
    metadata = {
        "snippet": {
            "title": title[:100],
            "description": description[:5000],
            "tags": [t.strip() for t in topic.YOUTUBE_TAGS.split(",") if t.strip()],
            "categoryId": YOUTUBE_CATEGORY_ID,
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en",
        },
        "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False},
    }
    t0 = time.perf_counter()
    # Upload 2 bước (resumable): gửi metadata lấy link upload, rồi gửi file vào link đó
    init = requests.post(
        "https://www.googleapis.com/upload/youtube/v3/videos",
        params={"uploadType": "resumable", "part": "snippet,status"},
        json=metadata,
        headers={**headers, "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(os.path.getsize(video_path))},
        timeout=30,
    )
    upload_url = _check_response(init, "YouTube upload init").headers["Location"]
    with open(video_path, "rb") as vf:
        resp = requests.put(upload_url, data=vf, headers={**headers, "Content-Type": "video/mp4"}, timeout=300)
    video_id = _check_response(resp, "YouTube upload").json()["id"]
    print(f"[INFO] YouTube: uploaded private video {video_id} in {time.perf_counter() - t0:.1f}s")
    return video_id


def recent_youtube_uploads(days: int = 3) -> list[dict]:
    """Video kênh đã upload trong `days` ngày qua, kể cả private (video bị REJECT không upload nên không có): tiêu đề và
    link bài nguồn lấy từ dòng "Source:" của mô tả (video đăng tay không có dòng này thì source_url rỗng)."""
    headers = _youtube_headers()
    resp = requests.get(f"{YOUTUBE_API}/channels", params={"part": "contentDetails", "mine": "true"}, headers=headers, timeout=30)
    channels = _check_response(resp, "YouTube channel").json().get("items") or []
    if not channels:
        return []
    uploads = channels[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    resp = requests.get(
        f"{YOUTUBE_API}/playlistItems",
        params={"part": "snippet", "playlistId": uploads, "maxResults": 50},
        headers=headers,
        timeout=30,
    )
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
    videos = []
    for item in _check_response(resp, "YouTube uploads").json().get("items") or []:
        snippet = item["snippet"]
        if datetime.datetime.fromisoformat(snippet["publishedAt"].replace("Z", "+00:00")) >= cutoff:
            source = re.search(r"^Source: (\S+)", snippet.get("description") or "", re.M)
            videos.append({"title": snippet["title"], "source_url": source.group(1) if source else ""})
    return videos


def schedule_youtube_video(video_id: str, publish_at_utc: str) -> None:
    """Hẹn giờ đăng video private: YouTube tự chuyển sang public lúc publish_at_utc (ISO 8601, ví dụ 2026-12-09T01:00:00Z)."""
    headers = _youtube_headers()
    resp = requests.get(f"{YOUTUBE_API}/videos", params={"part": "status", "id": video_id}, headers=headers, timeout=30)
    items = _check_response(resp, f"YouTube get {video_id}").json().get("items") or []
    if not items:
        raise RuntimeError(f"YouTube video {video_id} not found on this channel")
    old = items[0]["status"]
    status = {k: old[k] for k in YOUTUBE_STATUS_FIELDS if k in old}
    status.setdefault("selfDeclaredMadeForKids", False)
    status.update({"privacyStatus": "private", "publishAt": publish_at_utc})
    resp = requests.put(
        f"{YOUTUBE_API}/videos", params={"part": "status"}, json={"id": video_id, "status": status}, headers=headers, timeout=30
    )
    _check_response(resp, f"YouTube schedule {video_id}")
