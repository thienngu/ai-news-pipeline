import time

from pipeline.config import ARTICLE_URLS, RENDER_ALL_STORIES, STORY_COUNT, TMP_DIR
from pipeline.fact_check import review_story
from pipeline.llm import generate_scripts_with_gemini, usage_cost_usd, usage_totals
from pipeline.publish import (
    recent_youtube_uploads,
    send_comment_draft,
    send_telegram_message,
    send_telegram_video,
    send_youtube_post_draft,
    upload_youtube_private,
    youtube_description,
    youtube_enabled,
)
from pipeline.publish_gate import publish_gate
from pipeline.render.video import build_short_video_hybrid
from pipeline.script_format import extract_stories_info, format_stories, person_named
from pipeline.sources import _norm_link, fetch_articles
from pipeline.subtitles import create_srt_from_script
from pipeline.tts import generate_mp3
from pipeline.utils import _safe_remove, get_audio_duration
from topics import TOPIC_NAME


def _recent_uploads() -> list[dict]:
    """Video đã upload 3 ngày qua để bỏ bài cùng sự kiện; lỗi (token hết hạn...) thì chạy như cũ."""
    try:
        uploads = recent_youtube_uploads(days=3)
    except Exception as exc:
        print(f"[WARN] Could not list recent YouTube uploads ({exc}); not avoiding covered stories")
        return []
    with_source = sum(1 for u in uploads if u["source_url"])
    print(
        f"[INFO] YouTube: {len(uploads)} video(s) uploaded in the last 3 days ({with_source} with a source link): "
        f"{[u['title'] for u in uploads]}"
    )
    return uploads


def _top_up_stories(stories: list[dict], articles: list[dict], covered: list[str]) -> list[dict]:
    """Gemini đôi khi viết thiếu tin (11/12 2/5, 14/12 4/5): hỏi thêm 1 lần từ các bài chưa dùng, tránh cả tin vừa viết.
    Lỗi thì giữ số tin đang có."""
    missing = STORY_COUNT - len(stories)
    used = {_norm_link(st["source_url"]) for st in stories}
    unused = [a for a in articles if _norm_link(a["link"]) not in used]
    if missing <= 0 or not unused:
        return []
    print(f"[INFO] Gemini wrote {len(stories)}/{STORY_COUNT} stories; asking for {missing} more from {len(unused)} unused article(s)")
    try:
        text = generate_scripts_with_gemini(unused, story_count=missing, covered=covered + [st["title"] for st in stories])
    except Exception as exc:
        print(f"[WARN] Top-up failed ({type(exc).__name__}); keeping {len(stories)} stories")
        return []
    extra = [st for st in extract_stories_info(text, articles) if _norm_link(st["source_url"]) not in used][:missing]
    print(f"[INFO] Top-up added {len(extra)} story(ies): {[st['title'] for st in extra]}")
    return extra


def main() -> None:
    t_start = time.perf_counter()
    print(f"[INFO] Topic: {TOPIC_NAME}")
    articles = fetch_articles(hours=24, max_items=12, links=ARTICLE_URLS)
    if not articles:
        raise RuntimeError("No AI articles fetched from RSS feeds.")

    # Chạy lại bài chỉ định thì không tránh tin đã làm: chính các bài đó thường vừa được upload
    recent = _recent_uploads() if youtube_enabled() and not ARTICLE_URLS else []
    covered = [u["title"] for u in recent]
    # Chỉ dặn Gemini thì vẫn bị chọn lại bài đã đăng (18/12 tin Grok): bỏ hẳn bài trùng link nguồn trước khi gửi Gemini
    done_links = {_norm_link(u["source_url"]) for u in recent if u["source_url"]}
    skipped = [a["title"] for a in articles if _norm_link(a["link"]) in done_links]
    if skipped:
        articles = [a for a in articles if _norm_link(a["link"]) not in done_links]
        print(f"[INFO] Skipping {len(skipped)} article(s) already uploaded: {skipped}")
        if not articles:
            raise RuntimeError("Every fetched article was already uploaded in the last 3 days.")

    t0 = time.perf_counter()
    scripts_text = generate_scripts_with_gemini(articles, covered=covered)
    print(f"[INFO] LLM: script text received ({len(scripts_text)} chars) in {time.perf_counter() - t0:.1f}s")

    stories = extract_stories_info(scripts_text, articles)
    if not stories:
        send_telegram_message(scripts_text)
        print("[WARN] Could not parse structured stories from Gemini output; skipping video rendering.")
        return
    print(f"[INFO] Parsed {len(stories)} stories: {[st['title'] for st in stories]}")
    if RENDER_ALL_STORIES:
        stories += _top_up_stories(stories, articles, covered)

    targets = stories if RENDER_ALL_STORIES else stories[:1]
    # LLM đọc lại từng story so với bài gốc trước khi làm video; Telegram nhận bản đã kiểm tra
    t0 = time.perf_counter()
    targets = [review_story(st, articles) for st in targets]
    print(f"[INFO] Fact-check done in {time.perf_counter() - t0:.1f}s")
    send_telegram_message(format_stories(targets))
    for idx, st in enumerate(targets, start=1):
        t_story = time.perf_counter()
        print(f"[INFO] Story {idx}/{len(targets)}: {st['title']} | {st['source_url']}")
        mp3_path = f"{TMP_DIR}/story_{idx}.mp3"
        srt_path = f"{TMP_DIR}/story_{idx}.srt"
        mp4_path = f"{TMP_DIR}/story_{idx}.mp4"
        try:
            t0 = time.perf_counter()
            word_timings, voice = generate_mp3(st["script"], mp3_path)
            duration = get_audio_duration(mp3_path)
            print(
                f"[INFO] TTS: {duration:.1f}s audio, {len(word_timings)} words, voice {voice} "
                f"in {time.perf_counter() - t0:.1f}s"
            )
            create_srt_from_script(st["script"], duration, srt_path)
            photo_credits = build_short_video_hybrid(
                mp3_path=mp3_path,
                srt_path=srt_path,
                out_mp4=mp4_path,
                article_url=st["source_url"],
                visual_hint=st["visual"],
                visuals=st.get("visuals"),
                story_title=st["title"],
                spoken_script=st["script"],
                word_timings=word_timings,
                key_facts=st.get("key_facts"),
                person=person_named(st),
            )
            # Ghi giọng vào caption Telegram để biết video đăng lên thuộc nhóm thử nghiệm giọng nào
            caption = f"{st['title']}\n{st['source_url']}\nVoice: {voice}"
            # Cổng tự đăng chạy song song với review tay để so kết quả, chưa tự hẹn giờ đăng
            verdict, reasons = publish_gate(st, articles, mp4_path)
            gate = verdict + (" (" + "; ".join(reasons) + ")" if reasons else "")
            print(f"[INFO] Auto-publish gate {st['title']!r}: {gate}")
            if youtube_enabled() and verdict == "REJECT":
                # Nội dung nhiều khả năng sai: không upload, video vẫn gửi Telegram để xem lý do
                caption += "\nYouTube: not uploaded (rejected)"
            elif youtube_enabled():
                # Upload lỗi thì vẫn gửi Telegram như cũ để đăng tay
                try:
                    video_id = upload_youtube_private(mp4_path, st["title"], youtube_description(st["source_url"], photo_credits))
                    caption += f"\nYouTube (private): {video_id}"
                except Exception as exc:
                    print(f"[WARN] YouTube upload failed for {st['title']!r}: {exc}")
                    caption += "\nYouTube: upload failed, post manually"
            # Để cuối vì caption bị cắt ở 1024 ký tự, không làm mất dòng mã video phía trên
            caption += f"\nAuto-publish: {gate}"
            # Telegram lỗi mạng (18/12 timeout lúc gửi video) thì bỏ qua để các tin sau vẫn chạy; video đã lên YouTube nếu không REJECT.
            # Chỉ in tên lỗi: chữ lỗi của requests có URL chứa bot token
            try:
                send_telegram_video(mp4_path, caption=caption)
                if st.get("comment"):
                    send_comment_draft(st["comment"])
                send_youtube_post_draft(st["title"], st["source_url"], photo_credits)
            except Exception as exc:
                print(f"[WARN] Telegram send failed for {st['title']!r} ({type(exc).__name__}); continuing")
            print(f"[INFO] Story {idx}/{len(targets)} done in {time.perf_counter() - t_story:.1f}s")
        finally:
            for p in (mp3_path, srt_path, mp4_path):
                _safe_remove(p)
    print(f"[INFO] Done: {len(targets)} video(s) in {time.perf_counter() - t_start:.1f}s")
    cost = usage_cost_usd()
    print(
        f"[INFO] LLM cost: {usage_totals['calls']} call(s), {usage_totals['input']} input + "
        f"{usage_totals['output']} output tokens = ${cost:.4f} at paid-tier price "
        f"(${cost / len(targets):.4f}/video)"
    )
