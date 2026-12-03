import random
import re
import uuid

from PIL import Image
import requests

from pipeline.config import TMP_DIR
from pipeline.utils import _safe_remove

# Wikimedia yêu cầu User-Agent ghi rõ tên tool + nơi liên hệ, thiếu thì có thể bị chặn
HEADERS = {"User-Agent": "ai-news-pipeline/1.0 (https://github.com/thienngu/ai-news-pipeline)"}


def _plain(html_text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html_text or "")).strip()


def _allowed_license(code: str) -> bool:
    """CC0 / public domain / CC BY; bỏ CC BY-SA (điều khoản chia sẻ tương tự không rõ khi ghép ảnh vào video) và giấy phép lạ."""
    code = code.lower()
    return code == "cc0" or code.startswith("pd") or bool(re.match(r"cc-by-\d", code))


def fetch_person_photo(name: str, run_id: str) -> tuple[str, str] | None:
    """Ảnh người thật trong tin từ Wikimedia Commons (báo dùng ảnh agency có bản quyền, stock không có ảnh người nổi tiếng).
    Trả về (đường dẫn ảnh, dòng ghi nguồn cho description) hoặc None."""
    try:
        resp = requests.get(
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrsearch": f'"{name}" filetype:bitmap',
                "gsrnamespace": 6,
                "gsrlimit": 20,
                "prop": "imageinfo",
                "iiprop": "url|size|mime|extmetadata",
                "iiurlwidth": 1080,
                "iiextmetadatafilter": "License|LicenseShortName|Artist",
            },
            headers=HEADERS,
            timeout=15,
        )
        resp.raise_for_status()
        pages = sorted((resp.json().get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 0))
    except Exception as exc:
        print(f"[WARN] Wikimedia Commons search failed ({name}): {exc}")
        return None

    # Tên file phải có đủ họ tên (kết quả tìm kiếm có cả ảnh chỉ nhắc tên trong mô tả, dễ ra ảnh người khác)
    name_words = re.findall(r"\w+", name.lower())
    eligible = []
    for page in pages:
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}
        license_code = _plain((meta.get("License") or {}).get("value", ""))
        artist = _plain((meta.get("Artist") or {}).get("value", ""))
        title_words = set(re.findall(r"\w+", page.get("title", "").lower()))
        if not all(w in title_words for w in name_words) or not _allowed_license(license_code):
            continue
        # Ảnh chụp chung ("Jensen Huang and Ro Khanna") làm người xem tưởng người kia cũng dính vào tin
        if re.search(r"\b(and|with)\b|&", page.get("title", "").lower()):
            continue
        if info.get("mime") not in ("image/jpeg", "image/png") or info.get("width", 0) < 600:
            continue
        # CC BY bắt buộc ghi tác giả: không có tên tác giả thì bỏ
        if license_code.startswith("cc-by") and not artist:
            continue
        license_name = _plain((meta.get("LicenseShortName") or {}).get("value", "")) or license_code
        credit = f"Photo: {artist[:80] or 'Wikimedia Commons'} / {license_name} / {info.get('descriptionurl', '')}"
        eligible.append((info.get("thumburl") or info.get("url"), credit))
    if not eligible:
        print(f"[INFO] Wikimedia Commons: no usable photo of {name!r}")
        return None

    # Chọn ngẫu nhiên trong vài ảnh đầu để các video cùng nhân vật không dùng chung 1 ảnh
    img_url, credit = random.choice(eligible[:3])
    out_path = f"{TMP_DIR}/wmc_{run_id}_{uuid.uuid4().hex[:8]}.jpg"
    try:
        r = requests.get(img_url, headers=HEADERS, timeout=20)
        r.raise_for_status()
        with open(out_path, "wb") as f:
            f.write(r.content)
        with Image.open(out_path) as im:
            im.convert("RGB").save(out_path, "JPEG", quality=90)
    except Exception as exc:
        print(f"[WARN] Wikimedia Commons download failed ({img_url}): {exc}")
        _safe_remove(out_path)
        return None
    print(f"[INFO] Wikimedia Commons photo of {name!r}: {credit}")
    return out_path, credit
