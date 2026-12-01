from pipeline.images.article import fetch_article_images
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
) -> list[tuple[str, int | None]]:
    """Ảnh bài gốc trước (chỉ nguồn được phép), thiếu thì bù ảnh stock đã qua Gemini xem; đã lọc ảnh trắng/trùng.
    Trả về (ảnh, chỉ số VISUAL sinh ra ảnh; None = ảnh bài gốc hoặc query bù) để xếp ảnh đúng nhịp truyện."""
    photo_pool: list[tuple[str, int | None]] = []
    seen_hashes: list[int] = []

    # Ưu tiên toàn bộ ảnh của bài báo gốc (đúng nội dung câu chuyện); tải dư vì og/twitter/thân bài hay trùng ảnh
    for p in fetch_article_images(article_url, max_images=photo_segments * 2, story_context=story_context):
        temp_files.append(p)
        if _accept_photo(p, seen_hashes):
            photo_pool.append((p, None))
    print(f"[INFO] Article images: {len(photo_pool)}")

    query_plan = build_stock_queries(scene_hints)
    print(f"[INFO] Stock queries: {[q for q, _idx in query_plan]}")

    # Ảnh stock chỉ khớp chữ của query ("SAT test results" ra que thử thai) nên cho Gemini xem trước khi dùng;
    # tải dư 2 ảnh bù cho ảnh bị loại, vẫn thiếu thì tải thêm 1 lượt nữa
    queries = iter(query_plan)
    for spare in (2, 1):
        need = photo_segments - len(photo_pool)
        if need <= 0:
            break
        batch: list[tuple[str, int | None]] = []
        for q, visual_idx in queries:
            stock_hits = fetch_unsplash_pool(q, need_count=1, story_context=story_context, run_id=run_id)
            if not stock_hits:
                stock_hits = fetch_pixabay_pool(q, need_count=1, story_context=story_context, run_id=run_id)
            for p, _kind in stock_hits:
                temp_files.append(p)
                if _accept_photo(p, seen_hashes):
                    batch.append((p, visual_idx))
            if len(batch) >= need + spare:
                break
        if not batch:
            break
        photo_pool += drop_unrelated_photos(batch, scene_hints, story_context)
    return photo_pool
