import random
import re
import uuid

from PIL import Image
import requests

from pipeline.config import PIXABAY_API_KEY, TMP_DIR, UNSPLASH_ACCESS_KEY
from pipeline.images.filters import _has_bad_visual_tag, _is_suspect_image_url
from pipeline.utils import _make_run_id, _safe_remove
from topics import topic

# Từ chỉ góc máy/ánh sáng ("close up", "well lit") làm query trả về ảnh trừu tượng
QUERY_STOP_WORDS = {
    "show", "showing", "shows", "with", "from", "the", "and", "for", "over", "into", "while",
    "close", "closeup", "well", "lit", "bright", "modern", "clean", "shot", "scene", "view",
    "angle", "wide", "side", "top",
    # giới từ / tính từ chung chung làm trôi mất danh từ chính ("person scrolling through complex ...")
    "through", "across", "around", "onto", "under", "near", "behind", "complex", "various", "multiple",
    "different", "someone",
}
# Trạng từ đuôi -ly ("clearly", "quickly") làm query lệch; giữ lại vài danh từ đuôi -ly hay gặp
LY_NOUNS = {"supply", "assembly", "family", "anomaly", "monopoly", "italy", "rally", "butterfly"}


def _is_query_word(w: str) -> bool:
    if len(w) <= 2 or w in topic.BAD_VISUAL_TAGS or w in QUERY_STOP_WORDS:
        return False
    return not (w.endswith("ly") and len(w) > 4 and w not in LY_NOUNS)


def build_stock_queries(scene_hints: list[str]) -> list[tuple[str, int | None]]:
    """(query, chỉ số VISUAL): tối đa 5 từ có nghĩa của mỗi VISUAL (tối đa 6, giữ thứ tự),
    rồi tới query bù của chủ đề (chỉ số None)."""
    plan: list[tuple[str, int | None]] = []
    for idx, hint in enumerate(scene_hints[:6]):
        hint_words = [w for w in re.findall(r"[a-z0-9]+", hint.lower()) if _is_query_word(w)]
        if len(hint_words) >= 2:
            plan.append((" ".join(hint_words[:5]), idx))
    return plan + [(q, None) for q in topic.STOCK_FALLBACK_QUERIES]


# Ảnh đã tải trong lần chạy này: mỗi lần chạy ra nhiều video đăng cùng ngày nên tin sau không dùng lại ảnh của tin trước
_used_photo_ids: set[str] = set()
# Số kết quả lấy về khi chọn ngẫu nhiên: xáo 12 kết quả vẫn để ảnh laptop pEVjp7yIc2A lên 4/5 video ngày 07/12
SHUFFLE_PER_PAGE = 30


def fetch_unsplash_pool(
    query: str, need_count: int = 3, story_context: str = "", run_id: str = "", shuffle: bool = False
) -> list[tuple[str, str]]:
    if not UNSPLASH_ACCESS_KEY or need_count <= 0:
        return []
    rid = run_id or _make_run_id()
    try:
        resp = requests.get(
            "https://api.unsplash.com/search/photos",
            params={"query": query, "per_page": SHUFFLE_PER_PAGE if shuffle else 12, "orientation": "portrait"},
            headers={"Authorization": f"Client-ID {UNSPLASH_ACCESS_KEY}"},
            timeout=15,
        )
        resp.raise_for_status()
        results = resp.json().get("results") or []
    except Exception as exc:
        print(f"[WARN] Unsplash search failed ({query}): {exc}")
        return []
    # Cùng query thì kết quả trả về cùng thứ tự: query "<thương hiệu> logo" từng cho mọi tin Google cùng mở bằng 1 ảnh cốc
    if shuffle:
        random.shuffle(results)

    out: list[tuple[str, str]] = []
    for item in results:
        if len(out) >= need_count:
            break
        photo_id = str(item.get("id") or "")
        key = f"unsplash:{photo_id}"
        if key in topic.BLOCKED_STOCK_PHOTOS or key in _used_photo_ids:
            continue
        desc = " ".join(
            str(x or "")
            for x in [
                item.get("description"),
                item.get("alt_description"),
                " ".join(t.get("title", "") for t in (item.get("tags") or []) if isinstance(t, dict)),
            ]
        )
        if _has_bad_visual_tag(desc) or _is_suspect_image_url(desc, story_context=story_context):
            continue
        urls = item.get("urls") or {}
        raw_url = urls.get("raw") or ""
        # Ảnh dọc ~2400px để phủ khung 9:16 mà không phải phóng to
        if raw_url:
            img_url = f"{raw_url}{'&' if '?' in raw_url else '?'}fm=jpg&q=85&h=2400&fit=max"
        else:
            img_url = urls.get("regular") or urls.get("full")
        if not img_url or _is_suspect_image_url(img_url, story_context=story_context):
            continue
        # Mã ảnh trong tên file (hiện trong log) để review thấy ảnh sai thì thêm vào BLOCKED_STOCK_PHOTOS
        out_path = f"{TMP_DIR}/unsp_{rid}_{photo_id or uuid.uuid4().hex[:8]}.jpg"
        try:
            r = requests.get(img_url, timeout=15)
            r.raise_for_status()
            with open(out_path, "wb") as f:
                f.write(r.content)
            with Image.open(out_path) as im:
                im.convert("RGB").save(out_path, "JPEG", quality=90)
            out.append((out_path, "unsplash"))
            if photo_id:
                _used_photo_ids.add(key)
        except Exception:
            _safe_remove(out_path)
    return out


def fetch_pixabay_pool(
    query: str, need_count: int = 3, story_context: str = "", run_id: str = "", shuffle: bool = False
) -> list[tuple[str, str]]:
    if not PIXABAY_API_KEY or need_count <= 0:
        return []
    rid = run_id or _make_run_id()
    try:
        resp = requests.get(
            "https://pixabay.com/api/",
            params={
                "key": PIXABAY_API_KEY,
                "q": query,
                "image_type": "photo",
                "orientation": "vertical",
                "per_page": SHUFFLE_PER_PAGE if shuffle else 12,
                "safesearch": "true",
            },
            timeout=15,
        )
        resp.raise_for_status()
        hits = resp.json().get("hits") or []
    except Exception as exc:
        print(f"[WARN] Pixabay search failed ({query}): {exc}")
        return []
    if shuffle:
        random.shuffle(hits)

    out: list[tuple[str, str]] = []
    for hit in hits:
        if len(out) >= need_count:
            break
        if str(hit.get("type", "photo")).lower() != "photo":
            continue
        photo_id = str(hit.get("id") or "")
        key = f"pixabay:{photo_id}"
        if key in topic.BLOCKED_STOCK_PHOTOS or key in _used_photo_ids:
            continue
        tags = str(hit.get("tags") or "")
        img_url = hit.get("largeImageURL") or hit.get("webformatURL")
        if _has_bad_visual_tag(tags) or _is_suspect_image_url(f"{tags} {img_url}", story_context=story_context):
            continue
        if not img_url:
            continue
        out_path = f"{TMP_DIR}/pix_{rid}_{photo_id or uuid.uuid4().hex[:8]}.jpg"
        try:
            r = requests.get(img_url, timeout=15)
            r.raise_for_status()
            with open(out_path, "wb") as f:
                f.write(r.content)
            with Image.open(out_path) as im:
                im.convert("RGB").save(out_path, "JPEG", quality=90)
            out.append((out_path, "pixabay"))
            if photo_id:
                _used_photo_ids.add(key)
        except Exception:
            _safe_remove(out_path)
    return out
