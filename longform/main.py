"""Dựng 1 tập video dài: python -m longform.main longform/episodes/<tên tập>"""
import os
import sys
import time

from longform.episode import Episode, parse_episode
from longform.render import render_episode
from pipeline.config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, TMP_DIR
from pipeline.publish import send_telegram_message, upload_youtube_private, youtube_enabled
from topics import topic

EPISODES_DIR = "longform/episodes"
# Thư mục ra trong repo để workflow lưu file mp4 làm artifact (phòng khi upload YouTube lỗi)
OUT_DIR = "out/longform"
UPLOAD = os.environ.get("LONGFORM_UPLOAD", "true").strip().lower() == "true"


def _timestamp(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 60}:{s % 60:02d}"


def build_description(ep: Episode, chapters: list[tuple[float, str]]) -> str:
    parts = [ep.description] if ep.description else []
    parts.append("Chapters:\n" + "\n".join(f"{_timestamp(s)} {name}" for s, name in chapters))
    if ep.sources:
        parts.append("Sources:\n" + "\n".join(f"- {s}" for s in ep.sources))
    parts.append("Stock footage: Pixabay. Narration: AI text-to-speech.")
    parts.append(topic.YOUTUBE_HASHTAGS)
    return "\n\n".join(parts)


def main(episode_dir: str) -> None:
    t_start = time.perf_counter()
    name = os.path.basename(os.path.normpath(episode_dir))
    # Tên tập đến từ input của workflow: chỉ nhận thư mục nằm ngay trong longform/episodes
    path = os.path.join(EPISODES_DIR, name)
    if not name or name.startswith(".") or not os.path.isfile(os.path.join(path, "episode.md")):
        raise SystemExit(f"Episode not found: {path}/episode.md")
    ep = parse_episode(os.path.join(path, "episode.md"))
    print(f"[INFO] Episode {name}: {ep.title!r}, {len(ep.shots)} shots, voice {ep.voice}")

    work_dir = f"{TMP_DIR}/longform_{name}"
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(OUT_DIR, exist_ok=True)
    out_mp4 = os.path.abspath(f"{OUT_DIR}/{name}.mp4")
    chapters, clip_log, duration = render_episode(ep, work_dir, out_mp4)
    size_mb = os.path.getsize(out_mp4) / (1024 * 1024)
    print(f"[INFO] Rendered {out_mp4}: {duration / 60:.1f} min, {size_mb:.0f} MB in {time.perf_counter() - t_start:.0f}s")
    for line in clip_log:
        print(f"[INFO] Clip {line}")

    description = build_description(ep, chapters)
    print(f"[INFO] Description:\n{description}")
    youtube = "YouTube: upload skipped"
    if UPLOAD and youtube_enabled():
        try:
            video_id = upload_youtube_private(out_mp4, ep.title, description)
            youtube = f"YouTube (private): https://youtu.be/{video_id}"
        except Exception as exc:
            print(f"[WARN] YouTube upload failed: {exc}")
            youtube = "YouTube: upload failed, download the mp4 from the workflow artifacts"

    if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID:
        send_telegram_message(
            f"Long-form {name}: {ep.title}\n{duration / 60:.1f} min, {size_mb:.0f} MB\n{youtube}\n\n"
            "Stock clips (add bad ones to BLOCKED_VIDEOS in longform/stock_video.py):\n" + "\n".join(clip_log)
        )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -m longform.main longform/episodes/<episode>")
    main(sys.argv[1])
