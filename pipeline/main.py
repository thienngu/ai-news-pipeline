import time

from pipeline.config import ARTICLE_URLS, RENDER_ALL_STORIES, TMP_DIR
from pipeline.fact_check import review_story
from pipeline.llm import generate_scripts_with_gemini, usage_cost_usd, usage_totals
from pipeline.publish import (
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
from pipeline.script_format import extract_stories_info, format_stories
from pipeline.sources import fetch_articles
from pipeline.subtitles import create_srt_from_script
from pipeline.tts import generate_mp3
from pipeline.utils import _safe_remove, get_audio_duration
from topics import TOPIC_NAME


def main() -> None:
    t_start = time.perf_counter()
    print(f"[INFO] Topic: {TOPIC_NAME}")
    articles = fetch_articles(hours=24, max_items=12, links=ARTICLE_URLS)
    if not articles:
        raise RuntimeError("No AI articles fetched from RSS feeds.")

    t0 = time.perf_counter()
    scripts_text = generate_scripts_with_gemini(articles)
    print(f"[INFO] LLM: script text received ({len(scripts_text)} chars) in {time.perf_counter() - t0:.1f}s")

    stories = extract_stories_info(scripts_text, articles)
    if not stories:
        send_telegram_message(scripts_text)
        print("[WARN] Could not parse structured stories from Gemini output; skipping video rendering.")
        return
    print(f"[INFO] Parsed {len(stories)} stories: {[st['title'] for st in stories]}")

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
                person=st.get("person", ""),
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
            send_telegram_video(mp4_path, caption=caption)
            if st.get("comment"):
                send_comment_draft(st["comment"])
            send_youtube_post_draft(st["title"], st["source_url"], photo_credits)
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
