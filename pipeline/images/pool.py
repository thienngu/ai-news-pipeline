from pipeline.images.article import fetch_article_images
from pipeline.images.commons import fetch_person_photos
from pipeline.images.filters import _accept_photo
from pipeline.images.relevance import drop_unrelated_photos
from pipeline.images.stock import build_stock_queries, fetch_pixabay_pool, fetch_unsplash_pool


def collect_photo_pool(
    article_url: str,
    scene_hints: list[str],
    story_context: str,
    photo_segments: int,
    run_id: str,
    temp_files: list[str],
    opening_query: str | None = None,
    title_stems: set[str] | None = None,
    person: str = "",
    credits: dict[str, str] | None = None,
) -> list[tuple[str, int | None]]:
    """Ảnh bài gốc trước (chỉ nguồn được phép), thiếu thì bù ảnh stock đã qua Gemini xem; đã lọc ảnh trắng/trùng.
    Trả về (ảnh, chỉ số VISUAL sinh ra ảnh; None = ảnh bài gốc hoặc query bù) để xếp ảnh đúng nhịp truyện.
    opening_query: query tìm thêm ảnh cho khung hình đầu (gắn nhãn VISUAL_1); title_stems: để kiểm tra ảnh mở đầu Gemini chọn.
    person: tên người thật chính của tin để lấy ảnh Wikimedia Commons; credits: nhận {ảnh: dòng ghi nguồn}."""
    photo_pool: list[tuple[str, int | None]] = []
    seen_hashes: list[int] = []

    # Ưu tiên toàn bộ ảnh của bài báo gốc (đúng nội dung câu chuyện); tải dư vì og/twitter/thân bài hay trùng ảnh
    for p in fetch_article_images(article_url, max_images=photo_segments * 2, story_context=story_context):
        temp_files.append(p)
        if _accept_photo(p, seen_hashes):
            photo_pool.append((p, None))
    print(f"[INFO] Article images: {len(photo_pool)}")

    # Ảnh người thật đã khớp họ tên nên không cần Gemini xem. Lấy tới 3 ảnh khác nhau, rải từ VISUAL_3 tới cảnh cuối
    # để bớt ảnh stock: tin về người thật hay lọt ảnh stock chân dung người khác, màn hình app khác.
    # Không lên 2 shot đầu (2 shot đầu có card tiêu đề ở phần trên khung, hay che mặt người trong ảnh dọc)
    if person and len(photo_pool) < photo_segments:
        found = fetch_person_photos(person, run_id, count=min(3, photo_segments - len(photo_pool)))
        last_beat = len(scene_hints) - 1
        first_beat = min(2, last_beat)
        for k, (path, credit) in enumerate(found):
            temp_files.append(path)
            if _accept_photo(path, seen_hashes):
                beat = first_beat + round(k * (last_beat - first_beat) / max(len(found) - 1, 1))
                photo_pool.append((path, beat))
                if credits is not None:
                    credits[path] = credit

    query_plan = build_stock_queries(scene_hints)
    if opening_query:
        query_plan.insert(0, (opening_query, 0))
    print(f"[INFO] Stock queries: {[q for q, _idx in query_plan]}")

    need = photo_segments - len(photo_pool)
    if need <= 0:
        return photo_pool

    def fetch(q: str, visual_idx: int | None, count: int) -> list[tuple[str, int | None]]:
        # Query giống nhau ở nhiều tin (logo hãng, cảnh trong SCENE_CATALOG, query bù) trả về cùng thứ tự -> chọn ngẫu nhiên
        # trong 12 kết quả đầu để các video không lặp ảnh (4/5 video ngày 05/12 chung 1 ảnh laptop); VISUAL_1 Gemini tự viết
        # riêng cho từng tin nên giữ thứ tự liên quan nhất
        shuffle = q == opening_query or visual_idx != 0
        hits = fetch_unsplash_pool(q, need_count=count, story_context=story_context, run_id=run_id, shuffle=shuffle)
        # Pixabay tìm "nvidia logo" toàn ra ảnh khác (logo Porsche, cốc bia, điện thoại trên bãi biển) nên ảnh khung hình đầu
        # (VISUAL_1) chỉ lấy từ Unsplash; không có thì shot đầu dùng ảnh của cảnh kế tiếp
        if not hits and visual_idx != 0:
            hits = fetch_pixabay_pool(q, need_count=count, story_context=story_context, run_id=run_id, shuffle=shuffle)
        accepted = []
        for p, _kind in hits:
            temp_files.append(p)
            if _accept_photo(p, seen_hashes):
                accepted.append((p, visual_idx))
        return accepted

    # Ảnh stock chỉ khớp chữ của query ("SAT test results" ra que thử thai) nên cho Gemini xem trước khi dùng (1 lần/video).
    # Mỗi cảnh lấy 2 ảnh từ cùng 1 lần tìm để ảnh bị loại có ảnh cùng cảnh thay; query bù của chủ đề giống nhau
    # ở mọi tin (ra cùng ảnh ở mọi video) nên chỉ lấy 2 ảnh dự phòng
    candidates: list[tuple[str, int | None]] = []
    fillers = iter([q for q, idx in query_plan if idx is None])
    for q, visual_idx in query_plan:
        if visual_idx is not None:
            candidates += fetch(q, visual_idx, 2)
    for q in fillers:
        candidates += fetch(q, None, 1)
        if sum(1 for _p, v in candidates if v is None) >= 2:
            break
    kept = drop_unrelated_photos(candidates, scene_hints, story_context, title_stems)

    # Mỗi cảnh 1 ảnh trước, rồi ảnh thứ 2 của các cảnh, cuối cùng ảnh dự phòng -> cắt bớt ở cuối vẫn đủ các cảnh
    first, rest, seen_beats = [], [], set()
    for p, v in kept:
        if v is not None and v not in seen_beats:
            seen_beats.add(v)
            first.append((p, v))
        else:
            rest.append((p, v))
    photo_pool += first + rest

    # Vẫn thiếu thì lấy thêm ảnh từ query bù (ảnh công nghệ chung chung) để khỏi lặp ảnh trong video
    for q in fillers:
        if len(photo_pool) >= photo_segments:
            break
        topped = fetch(q, None, 1)
        if topped:
            print(f"[INFO] Topped up with unchecked filler photo for query {q!r}")
        photo_pool += topped
    return photo_pool
