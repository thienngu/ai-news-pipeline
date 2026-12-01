from pipeline.config import RENDER_ALL_STORIES, TMP_DIR
from pipeline.llm import generate_scripts_with_gemini
from pipeline.publish import send_telegram_message, send_telegram_video
from pipeline.render.video import build_short_video_hybrid
from pipeline.script_format import extract_stories_info
from pipeline.sources import fetch_articles
from pipeline.subtitles import create_srt_from_script
from pipeline.tts import generate_mp3
from pipeline.utils import _safe_remove, get_audio_duration


def main() -> None:
    articles = fetch_articles(hours=24, max_items=12)
    if not articles:
        raise RuntimeError("No AI articles fetched from RSS feeds.")

    scripts_text = generate_scripts_with_gemini(articles)
    send_telegram_message(scripts_text)

    stories = extract_stories_info(scripts_text, articles)
    if not stories:
        print("[WARN] Could not parse structured stories from Gemini output; skipping video rendering.")
        return

    targets = stories if RENDER_ALL_STORIES else stories[:1]
    for idx, st in enumerate(targets, start=1):
        mp3_path = f"{TMP_DIR}/story_{idx}.mp3"
        srt_path = f"{TMP_DIR}/story_{idx}.srt"
        mp4_path = f"{TMP_DIR}/story_{idx}.mp4"
        try:
            word_timings = generate_mp3(st["script"], mp3_path)
            duration = get_audio_duration(mp3_path)
            create_srt_from_script(st["script"], duration, srt_path)
            build_short_video_hybrid(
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
            )
            caption = f"{st['title']}\n{st['source_url']}"
            send_telegram_video(mp4_path, caption=caption)
        finally:
            for p in (mp3_path, srt_path, mp4_path):
                _safe_remove(p)
