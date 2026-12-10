import json
import os
import re
import subprocess

from pipeline.config import FRAME_H, FRAME_W, TMP_DIR
from pipeline.images.relevance import _thumbnail_jpeg
from pipeline.llm import generate_text
from pipeline.utils import _make_run_id, _safe_remove

# Cách nhau 3 giây để shot nào (mỗi shot ~3.5-4s) cũng có ít nhất 1 khung được xem; khung đầu là khung người xem thấy trước tiên
FRAME_STEP_SECONDS = 3.0
FIRST_FRAME_SECONDS = 0.5
# Shorts dài tối đa 3 phút
MAX_DURATION_SECONDS = 180

VIDEO_CHECK_PROMPT = """
You are the final reviewer of a vertical news video before it is published. The images are frames from the finished video, in order.

Flag a frame only when it clearly has one of these problems:
- Its main subject is a brand, logo, product, app screen or device of a company the story does not mention (a GeForce RTX graphics card in a story about OpenAI, an Intel chip in a story about Nvidia, a Samsung laptop in a story about Nvidia), so viewers would think that company is involved. Small logos on everyday laptops and phones are fine.
- It shows the face of a real person who is not clearly one of the people the story names, so viewers would take that person for someone in the story.
- It shows a flag, government building (outside or inside, such as a dome or rotunda), landmark or readable non-English text that does not match the country or place in the story or in the subtitle on that frame (the US Capitol under a subtitle about a shooting in Canada, a state capitol in a story about a company's SEC filing).
- It shows a chart, table or figures that the story (title, script and fact cards) does not report, so viewers would read them as this story's data.
- It could embarrass or upset viewers next to this story (medical, sexual, weapons, violence, death) when the story is not about that.
- Text on screen (the title header, subtitles, fact cards) is cut off, overlaps other text, or cannot be read.
Frames that suit the story's subject are fine, including generic tech scenes (laptops, phones, code on screens, circuit boards, offices). Text boxes showing the title or a fact card listed below are the video's own text, already checked: judge only whether that text is cut off or unreadable. Do not flag spelling, grammar or wording. When unsure, answer OK.

STORY
Title: {title}
Script: {script}
Fact cards: {key_facts}

FRAMES (time in the video)
{frames}

Answer with one line per frame and nothing else:
<number>: OK
<number>: PROBLEM - <what you see and why it is a problem, under 15 words>
""".strip()


def _probe(mp4_path: str) -> dict:
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height,duration:format=duration", "-of", "json", mp4_path],
        text=True,
    )
    return json.loads(out)


def _extract_frames(mp4_path: str, duration: float) -> list[tuple[float, bytes]]:
    run_id = _make_run_id()
    frames = []
    t = FIRST_FRAME_SECONDS
    # Chừa khoảng cuối: tua sát đuôi video thì ffmpeg không ra khung nào
    while t < duration - 0.25:
        path = f"{TMP_DIR}/check_{run_id}_{len(frames)}.jpg"
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", mp4_path, "-frames:v", "1", "-q:v", "3", path],
                check=True,
            )
            if os.path.exists(path):
                frames.append((t, _thumbnail_jpeg(path)))
        finally:
            _safe_remove(path)
        t += FRAME_STEP_SECONDS
    return frames


def check_video(mp4_path: str, story: dict) -> tuple[list[str], list[str]]:
    """Xem lại video thành phẩm trước khi đăng: lỗi kỹ thuật và khung hình sai (logo hãng khác, mặt người lạ, chữ bị che)
    -> lý do REJECT; Gemini lỗi hoặc trả lời thiếu -> lý do HOLD (chưa chấm được thì chờ duyệt tay).
    Lọc ảnh trước khi ghép (images/relevance.py) vẫn giữ: nó thay được ảnh xấu, bước này chỉ phát hiện."""
    info = _probe(mp4_path)
    streams = info.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    # Độ dài luồng hình (luồng tiếng có thể dài hơn chút) để không cắt khung ở chỗ không còn hình
    duration = float(video.get("duration") or info.get("format", {}).get("duration") or 0)
    reject = []
    if (video.get("width"), video.get("height")) != (FRAME_W, FRAME_H):
        reject.append(f"video is {video.get('width')}x{video.get('height')}, expected {FRAME_W}x{FRAME_H}")
    if not any(s.get("codec_type") == "audio" for s in streams):
        reject.append("no audio track")
    if not 0 < duration <= MAX_DURATION_SECONDS:
        reject.append(f"duration {duration:.1f}s is outside 0-{MAX_DURATION_SECONDS}s")
    if reject:
        return reject, []

    frames = _extract_frames(mp4_path, duration)
    times = [f"{i}: {int(t // 60)}:{t % 60:04.1f}" for i, (t, _img) in enumerate(frames, start=1)]
    try:
        reply = generate_text(
            # Thiếu fact card thì Gemini tưởng card số liệu của chính video là số liệu lạ (09/12 card "2.5 billion" tin DOJ)
            VIDEO_CHECK_PROMPT.format(
                title=story["title"],
                script=story["script"],
                key_facts="; ".join(story.get("key_facts") or []) or "none",
                frames="\n".join(times),
            ),
            images=[img for _t, img in frames],
            temperature=0,
        )
    except Exception as exc:
        return [], [f"video check failed ({type(exc).__name__})"]

    verdicts = {
        int(m.group(1)): (m.group(2).upper(), m.group(3).strip())
        for m in re.finditer(
            r"^[^\w\n]*(?:(?:image|frame)[ \t]*)?(\d+)[^\w\n]+(OK|PROBLEM)\b[^\w\n]*(.*)$", reply, flags=re.MULTILINE | re.IGNORECASE
        )
    }
    for i, (t, _img) in enumerate(frames, start=1):
        verdict, reason = verdicts.get(i, ("", ""))
        if verdict == "PROBLEM":
            reason = reason if len(reason) <= 100 else reason[:97].rstrip() + "..."
            reject.append(f"frame {int(t // 60)}:{t % 60:04.1f} {reason or 'no reason given'}")
    missing = sum(1 for i in range(1, len(frames) + 1) if i not in verdicts)
    print(f"[INFO] Video check: {len(frames)} frames, {len(reject)} problem(s), {missing} without a verdict")
    # Khung chưa có nhận xét là khung chưa được xem
    hold = [f"video check: {missing}/{len(frames)} frames without a verdict"] if missing else []
    return reject, hold
