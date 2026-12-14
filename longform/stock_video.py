import re

import requests

from pipeline.config import PIXABAY_API_KEY
from pipeline.images.filters import SENSITIVE_VISUAL_TAGS

# Không dùng BAD_VISUAL_TAGS của Shorts: danh sách đó loại cả "woman", "man", "building", "sky" nên clip văn phòng,
# tổng đài bị loại gần hết. Video dài chỉ loại cảnh nhạy cảm và hình vẽ/dựng 3D (dễ trông như AI tạo ra)
BAD_CLIP_TAGS = SENSITIVE_VISUAL_TAGS | {
    "cartoon", "anime", "3d", "render", "rendering", "cgi", "animation", "illustration", "logo", "meme",
    "christmas", "halloween",
}
# Clip hỏng với mọi video (watermark, hình lỗi) -> thêm "pixabay:<mã>" vào đây. Clip chỉ sai với lời đọc của 1 tập
# thì chặn bằng dòng BLOCK: trong episode.md của tập đó, vì tập khác có thể cần (cảnh gym cho tập về huấn luyện viên)
BLOCKED_VIDEOS: set[str] = set()
# Khung chỉ 1080p: chọn bản nhỏ nhất vẫn rộng đủ 1920px thay vì bản 4K nặng vài chục MB
MIN_WIDTH = 1920
# Clip đã dùng trong lần dựng này: cảnh sau không lặp lại clip của cảnh trước
_used: set[str] = set()


def _pick_rendition(videos: dict) -> dict | None:
    ok = [v for v in videos.values() if v.get("url") and (v.get("width") or 0) >= MIN_WIDTH]
    return min(ok, key=lambda v: v.get("size") or 0) if ok else None


def search_clips(query: str, blocked: set[str] | None = None) -> list[dict]:
    """Clip Pixabay cho query (hoặc "id=<mã>" để lấy đúng 1 clip), đã bỏ clip bị chặn (chung + blocked của tập),
    đã dùng, có tag nhạy cảm."""
    if not PIXABAY_API_KEY:
        raise RuntimeError("Missing PIXABAY_API_KEY")
    params = {"key": PIXABAY_API_KEY}
    if query.startswith("id="):
        params["id"] = query[3:].strip()
    else:
        params.update({"q": query, "video_type": "film", "safesearch": "true", "per_page": 30, "min_width": MIN_WIDTH})
    try:
        resp = requests.get("https://pixabay.com/api/videos/", params=params, timeout=20)
        resp.raise_for_status()
        hits = resp.json().get("hits") or []
    except Exception as exc:
        # Không in exc: thông báo lỗi của requests chứa URL kèm key
        print(f"[WARN] Pixabay video search failed ({query}): {type(exc).__name__}")
        return []

    clips = []
    for hit in hits:
        key = f"pixabay:{hit.get('id')}"
        tags = set(re.findall(r"[a-z0-9-]+", str(hit.get("tags") or "").lower()))
        if key in BLOCKED_VIDEOS or key in (blocked or set()) or key in _used or tags & BAD_CLIP_TAGS:
            continue
        rendition = _pick_rendition(hit.get("videos") or {})
        if rendition:
            clips.append(
                {
                    "key": key,
                    "page": hit.get("pageURL", ""),
                    "url": rendition["url"],
                    "thumb": rendition.get("thumbnail", ""),
                    "tags": hit.get("tags", ""),
                }
            )
    return clips


def download_clip(clip: dict, out_path: str) -> bool:
    try:
        with requests.get(clip["url"], stream=True, timeout=60) as r:
            r.raise_for_status()
            with open(out_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=1 << 20):
                    f.write(chunk)
    except Exception as exc:
        print(f"[WARN] Pixabay download failed ({clip['key']}): {type(exc).__name__}")
        return False
    _used.add(clip["key"])
    return True
