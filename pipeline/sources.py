import datetime
from email.utils import parsedate_to_datetime

import feedparser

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


def fetch_articles(hours: int = 24, max_items: int = 12) -> list[dict]:
    now = datetime.datetime.now(datetime.timezone.utc)
    cutoff = now - datetime.timedelta(hours=hours)

    recent_items = []
    fallback_items = []

    for source_name, url in topic.RSS_FEEDS:
        try:
            parsed = feedparser.parse(url)
            for entry in parsed.entries[:8]:
                title = clean_html(entry.get("title", ""))
                link = (entry.get("link") or "").strip()
                summary = clean_html(entry.get("summary") or entry.get("description") or "")[:400]
                if not title or not link:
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

    selected = recent_items if recent_items else fallback_items
    seen = set()
    unique_items = []
    for item in selected:
        key = item["title"].lower()
        if key not in seen:
            seen.add(key)
            unique_items.append(item)
        if len(unique_items) >= max_items:
            break

    return unique_items
