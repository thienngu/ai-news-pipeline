import asyncio
import difflib
import os
import re
import subprocess
import time

import aiohttp
import edge_tts

from pipeline.config import DEFAULT_TTS_VOICES, TTS_PITCH, TTS_RATE, TTS_VOICE
from topics import topic

# Dịch vụ đọc của Edge thỉnh thoảng ngắt kết nối trước khi gửi audio (lỗi tạm / chặn IP máy GitHub):
# thử lại sau 5s rồi 15s, lần cuối đổi sang giọng còn lại
TTS_RETRY_DELAYS_SECONDS = (5, 15)


def prepare_text_for_tts(text: str) -> str:
    for pattern, repl in topic.TTS_REPLACEMENTS.items():
        text = re.sub(pattern, repl, text)

    text = re.sub(r"\$(\d+(?:\.\d+)?)\s?[Bb]\b", r"\1 billion dollars", text)
    text = re.sub(r"\$(\d+(?:\.\d+)?)\s?[Mm]\b", r"\1 million dollars", text)
    text = re.sub(r"(\d+(?:\.\d+)?)%", r"\1 percent", text)

    text = text.replace(" - ", " — ")
    text = text.replace("...", " — ")
    text = re.sub(r"([.!?])([A-Za-z])", r"\1 \2", text)
    text = re.sub(r"\s{2,}", " ", text).strip()
    return text


async def _synth_mp3_async(
    text: str,
    output_path: str,
    voice: str = TTS_VOICE,
    rate: str = TTS_RATE,
    pitch: str = TTS_PITCH,
) -> list[tuple[float, float, str]]:
    """Tổng hợp giọng nói MP3 và thu thập mốc thời gian từng từ được đọc (WordBoundary)."""
    natural_text = prepare_text_for_tts(text)
    # edge-tts >= 7 mặc định chỉ trả SentenceBoundary; phải yêu cầu WordBoundary mới có mốc từng từ
    communicate = edge_tts.Communicate(
        text=natural_text,
        voice=voice,
        rate=rate,
        pitch=pitch,
        boundary="WordBoundary",
    )
    word_timings: list[tuple[float, float, str]] = []
    with open(output_path, "wb") as audio_file:
        async for chunk in communicate.stream():
            ctype = chunk.get("type")
            if ctype == "audio":
                audio_file.write(chunk["data"])
            elif ctype == "WordBoundary":
                start_s = float(chunk.get("offset", 0)) / 10_000_000.0
                dur_s = float(chunk.get("duration", 0)) / 10_000_000.0
                word_txt = str(chunk.get("text", "")).strip()
                if word_txt:
                    word_timings.append((start_s, start_s + max(dur_s, 0.05), word_txt))
    return word_timings


def align_script_words(script_text: str, spoken: list[tuple[float, float, str]]) -> list[tuple[float, float, str]]:
    """Gán mốc thời gian của từ được đọc (đã đổi cách đọc, mất dấu câu) về từng từ gốc của script.

    Nhờ đó phụ đề hiện đúng chữ gốc ("OpenAI", "$5B", "policy,") nhưng vẫn khớp giọng đọc.
    """
    words = script_text.split()
    if not words or not spoken:
        return []
    expanded: list[tuple[str, int]] = []
    for idx, w in enumerate(words):
        for tok in re.findall(r"[a-z0-9]+", prepare_text_for_tts(w).lower()):
            expanded.append((tok, idx))
    spoken_toks = [re.sub(r"[^a-z0-9]", "", t.lower()) for _s, _e, t in spoken]
    matcher = difflib.SequenceMatcher(None, [t for t, _idx in expanded], spoken_toks, autojunk=False)
    starts: list = [None] * len(words)
    ends: list = [None] * len(words)
    for a, b, size in matcher.get_matching_blocks():
        for k in range(size):
            idx = expanded[a + k][1]
            s, e, _t = spoken[b + k]
            if starts[idx] is None:
                starts[idx] = s
            ends[idx] = e
    if all(s is None for s in starts):
        return []

    # Từ không khớp (ký hiệu, số đọc khác): chia đều khoảng giữa hai từ đã khớp
    n = len(words)
    i = 0
    while i < n:
        if starts[i] is not None:
            i += 1
            continue
        j = i
        while j < n and starts[j] is None:
            j += 1
        t0 = ends[i - 1] if i > 0 else (starts[j] if j < n else 0.0)
        t1 = starts[j] if j < n else t0 + 0.3 * (j - i)
        step = max(t1 - t0, 0.0) / (j - i)
        for k in range(i, j):
            starts[k] = t0 + step * (k - i)
            ends[k] = starts[k] + step
        i = j
    return [(starts[k], max(ends[k], starts[k] + 0.05), words[k]) for k in range(n)]


# Giọng bắt đầu sau 0.4s: tai nghe Bluetooth / trình phát trên điện thoại hay nuốt mất phần âm thanh đầu tiên
SPEECH_LEAD_IN_SECONDS = 0.4


def _prepend_silence(mp3_path: str, seconds: float) -> None:
    padded = f"{mp3_path}.lead.mp3"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", mp3_path,
         "-af", f"adelay={int(seconds * 1000)}:all=1", "-c:a", "libmp3lame", "-q:a", "2", padded],
        check=True,
    )
    os.replace(padded, mp3_path)


def generate_mp3(text: str, output_path: str, voice: str = TTS_VOICE) -> tuple[list[tuple[float, float, str]], str]:
    """Tạo MP3 (có khoảng lặng đầu), trả về (mốc thời gian theo từng từ gốc của script, giọng thực tế đã dùng);
    mốc rỗng nếu TTS không trả mốc."""
    parent = os.path.dirname(output_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    backup_voice = next((v for v in DEFAULT_TTS_VOICES if v != voice), voice)
    for attempt, delay in enumerate((*TTS_RETRY_DELAYS_SECONDS, None), start=1):
        use_voice = voice if delay is not None else backup_voice
        try:
            spoken = asyncio.run(_synth_mp3_async(text, output_path, use_voice))
            break
        except (edge_tts.exceptions.EdgeTTSException, aiohttp.ClientError, asyncio.TimeoutError) as exc:
            if delay is None:
                raise
            print(f"[WARN] TTS attempt {attempt} failed ({type(exc).__name__}: {exc}); retrying in {delay}s")
            time.sleep(delay)
    _prepend_silence(output_path, SPEECH_LEAD_IN_SECONDS)
    lead = SPEECH_LEAD_IN_SECONDS
    return [(s + lead, e + lead, w) for s, e, w in align_script_words(text, spoken)], use_voice
