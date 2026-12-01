import re

from PIL import Image, ImageStat

from pipeline.layout import _displayed_region
from topics import topic


def _is_suspect_image_url(img_url_or_text: str, story_context: str = "") -> bool:
    low = (img_url_or_text or "").lower()
    if any(tok in low for tok in topic.SUSPECT_IMAGE_TOKENS):
        return True

    ctx_low = story_context.lower()
    for entity, forbidden_list in topic.ENTITY_BRAND_CONFLICTS.items():
        if re.search(rf"\b{re.escape(entity)}\b", ctx_low):
            if any(bad in low for bad in forbidden_list):
                return True

    # Ảnh mang tên sản phẩm mà câu chuyện không nhắc tới (vd app DeepSeek trong tin về ARTEX)
    # khiến người xem tưởng sản phẩm đó liên quan
    for brand in topic.PRODUCT_BRANDS:
        pattern = rf"\b{re.escape(brand)}\b"
        if re.search(pattern, low) and not re.search(pattern, ctx_low):
            return True

    return False


# Ảnh nhạy cảm, dễ gây phản cảm khi ghép với tin tức bất kỳ (vd lính cầm súng, đài tưởng niệm Holocaust)
SENSITIVE_VISUAL_TAGS = {
    "military", "soldier", "soldiers", "army", "troops", "marine", "marines", "weapon", "weapons", "gun", "guns",
    "rifle", "rifles", "firearm", "firearms", "ammunition", "war", "warfare", "combat", "battle", "tank", "missile",
    "bomb", "explosion", "terror", "terrorism", "memorial", "holocaust", "cemetery", "grave", "graves", "tomb",
    "funeral", "coffin", "mourning", "blood", "injury", "wounded", "corpse", "prison", "jail",
}


def _has_bad_visual_tag(tags_or_text: str) -> bool:
    tokens = set(re.findall(r"[a-z0-9-]+", (tags_or_text or "").lower()))
    return bool(tokens & (topic.BAD_VISUAL_TAGS | SENSITIVE_VISUAL_TAGS))


def _is_low_detail_or_blank(img: Image.Image) -> bool:
    """Loại ảnh gần như trắng/sáng trơn hoặc quá bệt, thiếu chi tiết chủ thể."""
    thumb = img.convert("RGB").resize((160, 160))
    stat = ImageStat.Stat(thumb)
    mean_luma = sum(stat.mean) / 3.0
    mean_std = sum(stat.stddev) / 3.0
    # Ảnh quá sáng gần trắng (> 232) hoặc quá thiếu tương phản (< 24) dễ ra mảng trơn khi crop
    return mean_luma > 232.0 or mean_std < 24.0


def _image_dhash(img: Image.Image) -> int:
    px = list(img.convert("L").resize((9, 8)).getdata())
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | int(px[row * 9 + col] > px[row * 9 + col + 1])
    return bits


def _accept_photo(path: str, seen_hashes: list[int]) -> bool:
    """Loại ảnh trắng/bệt ở vùng lên hình và ảnh trùng (cùng ảnh khác kích thước/nguồn)."""
    try:
        with Image.open(path) as im:
            im = im.convert("RGB")
            if _is_low_detail_or_blank(_displayed_region(im)):
                return False
            img_hash = _image_dhash(im)
    except Exception:
        return False
    if any(bin(img_hash ^ s).count("1") <= 6 for s in seen_hashes):
        return False
    seen_hashes.append(img_hash)
    return True
