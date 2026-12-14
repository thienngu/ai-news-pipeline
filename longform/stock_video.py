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
# Review thấy clip sai (chữ/logo trên hình, cảnh gợi ý sai nội dung) -> thêm "pixabay:<mã>" (mã in trong log/Telegram)
BLOCKED_VIDEOS: set[str] = {
    "pixabay:170305",  # điện thoại mở trang "Introducing ChatGPT" của OpenAI, hiện lúc đọc về Agentforce của Salesforce (tập 1)
    "pixabay:168312",  # màn hình giao diện ChatGPT, cùng chỗ trên (tập 1)
    "pixabay:293085",  # phụ nữ tập thể dục: query "training new employee" hiểu thành tập luyện (tập 1)
    "pixabay:148208",  # phụ nữ tập gym, cùng query trên (tập 1)
    "pixabay:135162",  # người tập máy kéo xô trong phòng gym, cùng query trên (tập 1)
    "pixabay:2339",  # bàn cà phê có salad, hiện lúc đọc "AI is often a co-worker" (tập 1)
    "pixabay:32938",  # người vlog nói và ra dấu trước camera, hiện lúc đọc về nghiên cứu Stanford (tập 1)
    "pixabay:26022",  # cô gái cầm điện thoại ngoài công viên ban đêm, hiện lúc đọc về tổng đài (tập 1)
    # Lọt qua bước Gemini duyệt ảnh poster (tập 1, lần dựng thứ 2)
    "pixabay:44509",  # dòng sông giữa thành phố, ra từ query "call center agent"
    "pixabay:34621",  # phòng khám, người đeo khẩu trang và y tá, hiện lúc đọc "human agents working remotely"
    "pixabay:39890",  # hành lang có chữ cái lớn và hình giống tờ tiền 100
}
# Khung chỉ 1080p: chọn bản nhỏ nhất vẫn rộng đủ 1920px thay vì bản 4K nặng vài chục MB
MIN_WIDTH = 1920
# Clip đã dùng trong lần dựng này: cảnh sau không lặp lại clip của cảnh trước
_used: set[str] = set()


def _pick_rendition(videos: dict) -> dict | None:
    ok = [v for v in videos.values() if v.get("url") and (v.get("width") or 0) >= MIN_WIDTH]
    return min(ok, key=lambda v: v.get("size") or 0) if ok else None


def search_clips(query: str) -> list[dict]:
    """Clip Pixabay cho query (hoặc "id=<mã>" để lấy đúng 1 clip), đã bỏ clip bị chặn, đã dùng, có tag nhạy cảm."""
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
        if key in BLOCKED_VIDEOS or key in _used or tags & BAD_CLIP_TAGS:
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
