import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

import feedparser

from pipeline.article_text import fetch_article_text
from pipeline.utils import clean_html
from topics import topic


def parse_published_dt(entry):
    for field in ("published", "updated"):
        raw = entry.get(field)
        if raw:
            try:
                dt = parsedate_to_datetime(raw)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=datetime.timezone.utc)
                return dt.astimezone(datetime.timezone.utc)
            except Exception:
                pass
    for struct_field in ("published_parsed", "updated_parsed"):
        st = entry.get(struct_field)
        if st:
            try:
                return datetime.datetime(*st[:6], tzinfo=datetime.timezone.utc)
            except Exception:
                pass
    return None


def fetch_articles(hours: int = 24, max_items: int = 12, links: list[str] | None = None) -> list[dict]:
    now = datetime.datetime.now(datetime.timezone.utc)
    cutoff = now - datetime.timedelta(hours=hours)
    # Chạy lại bài chỉ định (tin bị loại, sau khi sửa bot): tìm trong cả feed, bỏ giới hạn 8 bài mới nhất và mốc thời gian
    wanted = {_norm_link(u) for u in links or []}

    recent_items = []
    fallback_items = []

    for source_name, url in topic.RSS_FEEDS:
        try:
            parsed = feedparser.parse(url)
            print(f"[INFO] RSS {source_name}: {len(parsed.entries)} entries")
            if not parsed.entries:
                reason = getattr(parsed, "bozo_exception", None) or "no error reported"
                print(f"[WARN] RSS {source_name} empty (HTTP status {getattr(parsed, 'status', 'n/a')}, {reason})")
            for entry in parsed.entries if wanted else parsed.entries[:8]:
                title = clean_html(entry.get("title", ""))
                link = (entry.get("link") or "").strip()
                summary = clean_html(entry.get("summary") or entry.get("description") or "")[:400]
                if not title or not link:
                    continue
                if wanted and _norm_link(link) not in wanted:
                    continue

                pub_dt = parse_published_dt(entry)
                item = {
                    "source": source_name,
                    "title": title,
                    "link": link,
                    "summary": summary,
                    "published_utc": pub_dt.isoformat() if pub_dt else "unknown",
                }
                fallback_items.append(item)
                if pub_dt and pub_dt >= cutoff:
                    recent_items.append(item)
        except Exception as exc:
            print(f"[WARN] Failed to fetch {source_name}: {exc}")

    selected = recent_items if recent_items and not wanted else fallback_items
    seen = set()
    unique_items = []
    for item in selected:
        key = item["title"].lower()
        if key not in seen:
            seen.add(key)
            unique_items.append(item)
        if len(unique_items) >= max_items:
            break

    if not recent_items and not wanted:
        print(f"[WARN] No article in the last {hours}h, using latest entries instead")
    print(f"[INFO] Articles: {len(unique_items)} selected ({len(recent_items)} from the last {hours}h)")
    missing = wanted - {_norm_link(item["link"]) for item in unique_items}
    if missing:
        print(f"[WARN] Requested articles not found in any feed: {sorted(missing)}")

    # Gửi kèm chữ thân bài để LLM viết đúng nội dung; chỉ tải link cùng site với feed của nó
    feed_urls = dict(topic.RSS_FEEDS)
    for item in unique_items:
        same_site = _same_site(item["link"], feed_urls.get(item["source"], ""))
        item["article_text"] = fetch_article_text(item["link"]) if same_site else ""
    with_text = [len(item["article_text"]) for item in unique_items if item["article_text"]]
    avg_chars = sum(with_text) // len(with_text) if with_text else 0
    print(f"[INFO] Article text: {len(with_text)}/{len(unique_items)} fetched (avg {avg_chars} chars)")
    return unique_items


def _same_site(link: str, feed_url: str) -> bool:
    """https và cùng tên miền chính với feed (vd www.theverge.com ~ theverge.com)."""
    def site(url: str) -> str:
        return ".".join((urlparse(url).hostname or "").lower().split(".")[-2:])
    return urlparse(link).scheme == "https" and bool(site(link)) and site(link) == site(feed_url)


def _norm_link(url: str) -> str:
    return url.split("?", 1)[0].rstrip("/").lower()
