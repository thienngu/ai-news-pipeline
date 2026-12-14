import io
import re

import requests
from PIL import Image

from pipeline.llm import generate_text

CLIP_CHECK_PROMPT = """
You are the photo editor for a documentary-style YouTube video. Each image is the poster frame of a stock video clip that would play while the narrator reads the NARRATION below. Decide for each image whether its clip can play under that narration.

DROP an image only when it is clearly wrong:
- It shows an activity or place unrelated to the narration (a gym workout for "training new employees", a cafe meal for "people still in the job", a beach or park for call-center work).
- Its main subject is a specific brand, app screen, product or logo (a ChatGPT or OpenAI screen, a soda can), because viewers would think that company is the one in the narration. Small logos on everyday laptops and phones, like the Apple logo, are fine.
- It shows readable text, a chart or a dashboard of figures, because viewers would read it as data from the story.
- A person poses, talks or gestures to the camera like a vlogger or an advertisement.
- It could embarrass or upset viewers: medical, sexual, weapons, violence, death, protests or politics.
- It looks like a drawing, a 3D render or an AI-generated image.
KEEP everything else, including generic scenes that suit the topic (offices, people at computers, headsets, phones, city views). When unsure, KEEP.

VIDEO TOPIC
{topic}

NARRATION
{narration}

Answer with one line per image and nothing else:
<number>: KEEP
<number>: DROP - <short reason>
""".strip()


def _thumb(url: str) -> bytes | None:
    try:
        r = requests.get(url, timeout=15)
        r.raise_for_status()
        with Image.open(io.BytesIO(r.content)) as im:
            im = im.convert("RGB")
            im.thumbnail((768, 768))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=80)
        return buf.getvalue()
    except Exception:
        return None


def drop_unfit_clips(clips: list[dict], narration: str, topic: str) -> list[dict]:
    """Gemini xem ảnh poster của clip stock và loại clip lạc lời đọc mà từ khóa không lường trước
    (tập 1: "training new employee" ra cảnh tập gym, query AI ra màn hình ChatGPT khi đang nói về Salesforce).
    Clip không tải được ảnh poster thì bỏ; lỗi gọi Gemini thì giữ nguyên để vẫn ra video."""
    checked = [(c, img) for c in clips if (img := _thumb(c.get("thumb", "")))]
    if not checked:
        return []
    try:
        reply = generate_text(
            CLIP_CHECK_PROMPT.format(topic=topic, narration=narration),
            images=[img for _c, img in checked],
            temperature=0,
        )
    except Exception as exc:
        print(f"[WARN] Clip check failed ({type(exc).__name__}); keeping {len(checked)} unchecked clip(s)")
        return [c for c, _img in checked]

    verdicts = {
        int(m.group(1)): (m.group(2).upper(), m.group(3).strip())
        for m in re.finditer(
            r"^[^\w\n]*(?:image[ \t]*)?(\d+)[^\w\n]+(KEEP|DROP)\b[^\w\n]*(.*)$", reply, flags=re.MULTILINE | re.IGNORECASE
        )
    }
    # Clip Gemini bỏ sót coi như chưa xem nên loại; không đọc được dòng nào thì giữ hết như khi gọi lỗi
    default = ("DROP", "no verdict") if verdicts else ("KEEP", "")
    kept = []
    for i, (clip, _img) in enumerate(checked, start=1):
        verdict, reason = verdicts.get(i, default)
        if verdict == "DROP":
            print(f"[INFO]   - dropped {clip['key']}: {reason or 'no reason given'}")
        else:
            kept.append(clip)
    print(f"[INFO] Clip check: kept {len(kept)}/{len(checked)} clip(s)")
    return kept
