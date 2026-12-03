import datetime

from pipeline.publish import send_telegram_message
from pipeline.sources import fetch_articles
from topics import TOPIC_NAME


def main() -> None:
    """Chỉ lấy tin (không gọi Gemini/TTS) rồi gửi danh sách lên Telegram, để xem có tin mới không trước khi chạy workflow làm video."""
    print(f"[INFO] Topic: {TOPIC_NAME}")
    # Cùng tham số với pipeline.main nên danh sách đúng là những bài lần chạy làm video tiếp theo sẽ thấy
    articles = fetch_articles(hours=24, max_items=12)
    now = datetime.datetime.now(datetime.timezone.utc)

    def age_hours(item: dict) -> float | None:
        try:
            return (now - datetime.datetime.fromisoformat(item["published_utc"])).total_seconds() / 3600
        except ValueError:
            return None

    items = sorted(articles, key=lambda a: (age_hours(a) is None, age_hours(a) or 0))
    lines = [f"News check: {len(items)} articles the next video run would see, newest first"]
    for idx, item in enumerate(items, start=1):
        age = age_hours(item)
        lines.append(f"\n{idx}. {'?' if age is None else f'{age:.0f}h'} ago · {item['source']}\n{item['title']}\n{item['link']}")
    if not items:
        lines.append("\nNo articles fetched; check the RSS warnings in the job log.")
    send_telegram_message("\n".join(lines))


if __name__ == "__main__":
    main()
