from pipeline.images.article import fetch_article_images
from pipeline.images.filters import _accept_photo
from pipeline.images.stock import build_stock_queries, fetch_pixabay_pool, fetch_unsplash_pool


def collect_photo_pool(
    article_url: str,
    scene_hints: list[str],
    story_context: str,
    photo_segments: int,
    run_id: str,
    temp_files: list[str],
) -> list[str]:
    """Ảnh bài gốc trước (chỉ nguồn được phép), thiếu thì bù ảnh stock; đã lọc ảnh trắng/trùng."""
    photo_pool: list[str] = []
    seen_hashes: list[int] = []

    # Ưu tiên toàn bộ ảnh của bài báo gốc (đúng nội dung câu chuyện); tải dư vì og/twitter/thân bài hay trùng ảnh
    for p in fetch_article_images(article_url, max_images=photo_segments * 2, story_context=story_context):
        temp_files.append(p)
        if _accept_photo(p, seen_hashes):
            photo_pool.append(p)
    print(f"[INFO] Article images: {len(photo_pool)}")

    stock_queries = build_stock_queries(scene_hints)
    print(f"[INFO] Stock queries: {stock_queries}")

    for q in stock_queries:
        if len(photo_pool) >= photo_segments:
            break
        stock_hits = fetch_unsplash_pool(q, need_count=1, story_context=story_context, run_id=run_id)
        if not stock_hits:
            stock_hits = fetch_pixabay_pool(q, need_count=1, story_context=story_context, run_id=run_id)
        for p, _kind in stock_hits:
            temp_files.append(p)
            if _accept_photo(p, seen_hashes):
                photo_pool.append(p)
    return photo_pool
