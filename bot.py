import asyncio
import datetime
from email.utils import parsedate_to_datetime
import html
import json
import os
import random
import re
import subprocess
import time
from urllib.parse import urljoin

import edge_tts
import feedparser
from PIL import Image, ImageDraw, ImageFilter, ImageFont
import requests

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
PIXABAY_API_KEY = os.environ.get("PIXABAY_API_KEY", "").strip()
UNSPLASH_ACCESS_KEY = os.environ.get("UNSPLASH_ACCESS_KEY", "").strip()

TTS_VOICE = os.environ.get("TTS_VOICE", "en-US-GuyNeural").strip()
TTS_RATE = os.environ.get("TTS_RATE", "+5%").strip()
TTS_PITCH = os.environ.get("TTS_PITCH", "+0Hz").strip()
RENDER_ALL_STORIES = os.environ.get("RENDER_ALL_STORIES", "false").strip().lower() == "true"

RSS_FEEDS = [
    ("TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/"),
    ("The Verge AI", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml"),
    ("VentureBeat AI", "https://venturebeat.com/category/ai/feed/"),
    ("Hugging Face Blog", "https://huggingface.co/blog/feed.xml"),
]

GEMINI_ENDPOINT = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    "gemini-2.5-flash:generateContent"
)

BAD_VISUAL_TAGS = {
    "food", "sushi", "roll", "rolls", "meal", "restaurant", "dining", "drink", "coffee", "tea",
    "table", "dish", "plate", "eat", "eating", "fruit", "vegetable", "cake", "pizza", "burger",
    "noodle", "salad", "concert", "stage", "singer", "music", "party", "wedding", "robot", "cyborg",
    "alien", "fantasy", "cartoon", "anime", "cosplay", "coral", "ocean", "underwater", "beach",
    "bed", "bedroom", "dress", "space", "star", "stars", "nebula", "cosmos", "night", "sky",
    "vintage", "retro", "old", "outdated", "note", "note9", "note20", "iphonex",
    "battery", "charging", "charger", "cable", "navigation", "button", "buttons", "keypad",
    "girl", "woman", "man", "model", "portrait", "selfie", "camera", "dslr", "lens", "microphone", "tripod",
}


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


def clean_html(text: str) -> str:
    no_tags = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", no_tags).strip()


def clean_telegram_text(text: str) -> str:
    text = re.sub(r"^\s*[-*_]{3,}\s*$", "", text, flags=re.MULTILINE)
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"[*`]+", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def fetch_articles(hours: int = 24, max_items: int = 12) -> list[dict]:
    now = datetime.datetime.now(datetime.timezone.utc)
    cutoff = now - datetime.timedelta(hours=hours)

    recent_items = []
    fallback_items = []

    for source_name, url in RSS_FEEDS:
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

# 1. Mở rộng danh sách từ khóa cấm để loại ảnh rác / lạc đề (sách, trang giấy, chữ trang trí...)
BAD_VISUAL_TAGS.update({
    "bible", "book", "books", "page", "pages", "handwriting", "writing", "note",
    "notebook", "paper", "journal", "text", "word", "words", "sign", "wood",
    "abuse", "hazard", "biohazard", "symbol",
})

import glob
import random


def pick_bgm_file(bgm_dir: str = "assets/bgm") -> str | None:
    """Chọn ngẫu nhiên 1 file nhạc nền trong thư mục (nếu có)."""
    if not os.path.isdir(bgm_dir):
        return None
    candidates = []
    for ext in ("*.mp3", "*.wav", "*.m4a", "*.ogg"):
        candidates.extend(glob.glob(os.path.join(bgm_dir, ext)))
    candidates = sorted(set(candidates))
    if not candidates:
        return None
    return random.choice(candidates)


def build_ffmpeg_mux_cmd(
    merged_bg: str,
    mp3_path: str,
    sub_filter: str,
    duration: float,
    out_mp4: str,
    bgm_path: str | None = None,
    bgm_volume: float = 0.06,
) -> list[str]:
    """Tạo lệnh FFmpeg ghép video + phụ đề + voiceover (+ nhạc nền nhỏ nếu có)."""
    fade_start = max(0.0, duration - 1.5)

    if bgm_path and os.path.exists(bgm_path):
        filter_complex = (
            f"[1:a]volume=1.0,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[voice];"
            f"[2:a]volume={bgm_volume},afade=t=out:st={fade_start:.2f}:d=1.5,"
            f"aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[bgm];"
            f"[voice][bgm]amix=inputs=2:duration=first:dropout_transition=2[aout]"
        )
        return [
            "ffmpeg",
            "-y",
            "-i",
            merged_bg,
            "-i",
            mp3_path,
            "-stream_loop",
            "-1",
            "-i",
            bgm_path,
            "-t",
            f"{duration:.2f}",
            "-vf",
            sub_filter,
            "-filter_complex",
            filter_complex,
            "-map",
            "0:v",
            "-map",
            "[aout]",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-shortest",
            out_mp4,
        ]

    # Trường hợp không tìm thấy file nhạc nền: giữ nguyên voiceover
    return [
        "ffmpeg",
        "-y",
        "-i",
        merged_bg,
        "-i",
        mp3_path,
        "-t",
        f"{duration:.2f}",
        "-vf",
        sub_filter,
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "23",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-shortest",
        out_mp4,
    ]

def generate_scripts_with_gemini(articles: list[dict], max_retries: int = 4) -> str:
    if not GEMINI_API_KEY:
        raise ValueError("Missing GEMINI_API_KEY environment variable.")

    articles_payload = json.dumps(articles, ensure_ascii=False, indent=2)

    prompt = f"""
You are a top-performing US/EU tech YouTuber and short-form video creator (think MKBHD meets Fireship—sharp, conversational, insightful, zero fluff).
From the list of articles below, pick the TOP 3 most impactful or intriguing AI stories for a US/EU audience.

STYLE & CULTURAL RULES FOR VOICEOVER:
- Write for the EAR, not the eye: use short, punchy sentences, natural contractions (it's, don't, here's, you're), and active voice.
- HOOK (First sentence): Start immediately with a concrete fact, specific actor, surprising number, or sharp conflict. NEVER start with "If you've ever...", "In today's fast-paced world...", "Your AI might be...", or "Listen up!".
- BODY: Include 1-2 concrete event details:
  1) Who made the claim/finding and what concrete behavior, incident, or technical/legal move happened.
  2) The company's or key stakeholder's main response, defense, or concrete action.
  Skip vague emotional filler or hype.
- ENDING (Last sentence): End with a sharp, concrete practical implication for developers, vendors, or everyday users tied directly to the event. NEVER end with a rhetorical question, and NEVER use clichés or grand sweeping phrases such as "fundamentally reshape", "impacting innovation across the industry", "two tech giants", "It's a stark reminder...", "Only time will tell...", "Can we truly trust...", or "This isn't just about X, it's about Y."
- Length: 85-105 words per script (~35-45 seconds spoken). Zero emojis, zero symbols, zero parentheses inside the SCRIPT section.
- Punctuation for natural TTS pacing: Use short sentences, em-dashes (—) for dramatic pauses, and question marks for rhetorical hooks so a neural voice reads with natural emphasis.

STRICT FORMATTING RULES:
- Do NOT include any intro or outro conversational text.
- Do NOT use any Markdown symbols such as **, *, ###, ---, or backticks. Plain text only.
- Follow this EXACT template for each story:

STORY 1
TITLE: <Punchy, curiosity-driven English title under 60 characters, non-clickbait>

SCRIPT:
<Clean spoken script ready directly for TTS>

VISUAL: <Specific clean tech subject, e.g. "Laptop screen showing code editor and AI assistant chat">
SOURCE: <Source URL>

(Leave one blank line between stories, then output STORY 2 and STORY 3 in the exact same structure.)

Articles:
{articles_payload}
""".strip()

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.45,
            "maxOutputTokens": 4096,
        },
    }

    retryable_status = {429, 500, 502, 503, 504}
    last_exc: Exception | None = None

    for attempt in range(1, max_retries + 1):
        try:
            resp = requests.post(
                f"{GEMINI_ENDPOINT}?key={GEMINI_API_KEY}",
                json=payload,
                timeout=60,
            )
            if resp.status_code in retryable_status:
                raise requests.HTTPError(
                    f"{resp.status_code} Server Error for url: {GEMINI_ENDPOINT}",
                    response=resp,
                )
            resp.raise_for_status()

            data = resp.json()
            candidates = data.get("candidates") or []
            if not candidates:
                raise RuntimeError(f"Gemini returned no candidates: {data}")

            parts = candidates[0].get("content", {}).get("parts", [])
            text = "\n".join(p.get("text", "") for p in parts if p.get("text")).strip()
            if not text:
                raise RuntimeError("Gemini returned empty text.")
            return clean_telegram_text(text)

        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, requests.HTTPError) as exc:
            last_exc = exc
            is_retryable = isinstance(exc, (requests.exceptions.Timeout, requests.exceptions.ConnectionError))
            if isinstance(exc, requests.HTTPError) and exc.response is not None:
                is_retryable = exc.response.status_code in retryable_status

            if not is_retryable or attempt == max_retries:
                raise

            sleep_sec = 2 ** attempt
            print(f"[WARN] Gemini attempt {attempt}/{max_retries} failed ({exc}). Retrying in {sleep_sec}s...")
            time.sleep(sleep_sec)

    if last_exc:
        raise last_exc
    raise RuntimeError("Unexpected failure in generate_scripts_with_gemini.")

def split_message(text: str, limit: int = 3900) -> list[str]:
    if len(text) <= limit:
        return [text]

    chunks = []
    current = ""
    for line in text.splitlines(keepends=True):
        if len(current) + len(line) > limit:
            if current:
                chunks.append(current.strip())
                current = ""
        if len(line) > limit:
            for i in range(0, len(line), limit):
                chunks.append(line[i : i + limit].strip())
        else:
            current += line

    if current.strip():
        chunks.append(current.strip())
    return chunks


def send_telegram_message(text: str) -> None:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        raise ValueError("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID environment variable.")

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    for chunk in split_message(text):
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": chunk,
            "disable_web_page_preview": True,
        }
        resp = requests.post(url, json=payload, timeout=30)
        resp.raise_for_status()
        time.sleep(0.5)


def get_audio_duration(mp3_path: str) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        mp3_path,
    ]
    out = subprocess.check_output(cmd, text=True).strip()
    return max(float(out), 4.0)


def format_srt_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    ms = int(round((seconds - int(seconds)) * 1000))
    total_sec = int(seconds)
    h = total_sec // 3600
    m = (total_sec % 3600) // 60
    s = total_sec % 60
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def format_ass_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    cs = int(round((seconds - int(seconds)) * 100))
    if cs >= 100:
        seconds += 1.0
        cs = 0
    total_sec = int(seconds)
    h = total_sec // 3600
    m = (total_sec % 3600) // 60
    s = total_sec % 60
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _is_highlight_word(word: str) -> bool:
    clean = re.sub(r"[^\w$%.-]", "", word)
    if not clean:
        return False
    if re.search(r"[\d$%]", clean):
        return True
    if clean.isupper() and len(clean) >= 2:
        return True
    return clean.lower() in {
        "ai", "free", "new", "live", "instant", "zero", "unlimited",
        "private", "privacy", "billion", "million", "faster", "first",
    }

def _word_weight(word: str) -> float:
    w = 1.0
    if re.search(r"[.!?]$", word):
        w += 1.35
    elif re.search(r"[,;:]$", word):
        w += 0.55
    if word == "—" or word.endswith("—"):
        w += 0.65
    return w


def _build_timed_chunks(script_text: str, duration: float, words_per_chunk: int = 3) -> list[tuple[float, float, list[str]]]:
    words = script_text.strip().split()
    if not words:
        return []

    raw_chunks = [words[i : i + words_per_chunk] for i in range(0, len(words), words_per_chunk)]
    chunk_weights = [sum(_word_weight(w) for w in ch) for ch in raw_chunks]
    total_weight = sum(chunk_weights) or float(len(words))

    timed: list[tuple[float, float, list[str]]] = []
    elapsed = 0.0
    for idx, (ch_words, ch_w) in enumerate(zip(raw_chunks, chunk_weights), start=1):
        seg_dur = duration * (ch_w / total_weight)
        start_t = elapsed
        end_t = duration if idx == len(raw_chunks) else elapsed + seg_dur
        elapsed = end_t
        timed.append((start_t, end_t, ch_words))
    return timed


def create_ass_from_script(script_text: str, duration: float, ass_path: str, words_per_chunk: int = 3) -> None:
    timed_chunks = _build_timed_chunks(script_text, duration, words_per_chunk=words_per_chunk)
    if not timed_chunks:
        return

    header = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,DejaVu Sans,54,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,"
        "-1,0,0,0,100,100,0,0,1,3,1,2,60,60,85,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events = []
    for start_t, end_t, c_words in timed_chunks:
        tokens = [
            f"{{\\c&H0000FFFF&}}{tok.replace('{', '(').replace('}', ')')}{{\\c&H00FFFFFF&}}"
            if _is_highlight_word(tok)
            else tok.replace("{", "(").replace("}", ")")
            for tok in c_words
        ]
        events.append(f"Dialogue: 0,{_format_ass_time(start_t)},{_format_ass_time(end_t)},Default,,0,0,0,,{' '.join(tokens)}")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(events) + "\n")


def _format_srt_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    ms = int(round((seconds - int(seconds)) * 1000))
    total_sec = int(seconds)
    return f"{total_sec // 3600:02d}:{(total_sec % 3600) // 60:02d}:{total_sec % 60:02d},{ms:03d}"


def _format_ass_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    cs = int(round((seconds - int(seconds)) * 100))
    if cs >= 100:
        seconds += 1.0
        cs = 0
    total_sec = int(seconds)
    return f"{total_sec // 3600}:{(total_sec % 3600) // 60:02d}:{total_sec % 60:02d}.{cs:02d}"

def create_srt_from_script(script_text: str, duration: float, srt_path: str, words_per_chunk: int = 3) -> None:
    timed_chunks = _build_timed_chunks(script_text, duration, words_per_chunk=words_per_chunk)
    if not timed_chunks:
        return

    lines = []
    for idx, (start_t, end_t, c_words) in enumerate(timed_chunks, start=1):
        lines.extend([str(idx), f"{_format_srt_time(start_t)} --> {_format_srt_time(end_t)}", " ".join(c_words), ""])
    with open(srt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

def extract_stories_info(formatted_text: str, articles: list[dict]) -> list[dict]:
    results = []
    blocks = re.split(r"(?=^STORY\s+\d+\b)", formatted_text.strip(), flags=re.MULTILINE)

    for idx, block in enumerate(blocks, start=1):
        block = block.strip()
        if not re.match(r"^STORY\s+\d+\b", block):
            continue

        title_match = re.search(r"^TITLE:\s*(.+)$", block, flags=re.MULTILINE)
        title = title_match.group(1).strip() if title_match else f"Story {idx}"

        script_match = re.search(
            r"^SCRIPT:\s*\n(.*?)(?=^\s*(?:VISUAL|SOURCE|STORY\s+\d+)\b|\Z)",
            block,
            flags=re.MULTILINE | re.DOTALL,
        )
        script_body = ""
        if script_match:
            script_body = script_match.group(1).strip()
            script_body = re.sub(r"\n+", " ", script_body)
            script_body = re.sub(r"\s{2,}", " ", script_body).strip()

        visual_match = re.search(r"^VISUAL:\s*(.+)$", block, flags=re.MULTILINE)
        visual_hint = visual_match.group(1).strip() if visual_match else title

        source_match = re.search(r"^SOURCE:\s*(https?://\S+)", block, flags=re.MULTILINE)
        source_url = source_match.group(1).strip() if source_match else ""
        if not source_url and idx - 1 < len(articles):
            source_url = articles[idx - 1].get("link", "")

        if script_body:
            results.append(
                {
                    "title": title,
                    "script": script_body,
                    "visual": visual_hint,
                    "source_url": source_url,
                }
            )

    return results


def prepare_text_for_tts(text: str) -> str:
    replacements = {
        r"\bCharacter\.AI\b": "Character A I",
        r"\bOpenAI\b": "Open A I",
        r"\bxAI\b": "X A I",
        r"\bGenAI\b": "Gen A I",
        r"\bUI/UX\b": "U I and U X",
        r"\bUS/EU\b": "U S and E U",
        r"\bCEO\b": "C E O",
        r"\bGPU\b": "G P U",
        r"\bGPUs\b": "G P Us",
        r"\bAPI\b": "A P I",
        r"\bAPIs\b": "A P Is",
        r"\bLLM\b": "L L M",
        r"\bLLMs\b": "L L Ms",
        r"\bAGs\b": "attorneys general",
        r"\bAG\b": "attorney general",
    }
    for pattern, repl in replacements.items():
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
) -> None:
    natural_text = prepare_text_for_tts(text)
    communicate = edge_tts.Communicate(
        text=natural_text,
        voice=voice,
        rate=rate,
        pitch=pitch,
    )
    await communicate.save(output_path)


def generate_mp3(text: str, output_path: str, voice: str = TTS_VOICE) -> None:
    asyncio.run(_synth_mp3_async(text, output_path, voice))


def _load_font(size: int, bold: bool = True):
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        ]
    )
    for fp in candidates:
        if os.path.exists(fp):
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _wrap_text_lines(draw: ImageDraw.ImageDraw, text: str, font, max_w: int, max_lines: int = 3) -> list[str]:
    clean = re.sub(r"\s+", " ", text).strip()
    words = clean.split()
    if not words:
        return []
    lines: list[str] = []
    cur = ""
    for w in words:
        test = f"{cur} {w}".strip()
        bbox = draw.textbbox((0, 0), test, font=font)
        if bbox[2] - bbox[0] <= max_w:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = w
            if len(lines) == max_lines:
                break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    return lines


def _extract_core_callout(sentence: str, fallback_title: str) -> str:
    """Rút gọn câu thành cụm ý chính 4-6 từ, trọn vẹn, không cắt ngang vế."""
    s = re.sub(r"\s+", " ", sentence).strip()
    for sep in ("—", ",", ";"):
        if sep in s:
            tail = s.split(sep)[-1].strip(" .!?")
            tail_words = tail.split()
            if 3 <= len(tail_words) <= 7 and tail_words[0].lower() not in {"to", "for", "with", "and", "or", "of"}:
                return " ".join(tail_words)

    words = [w.strip(".,!?") for w in s.split() if w != "—"]
    stop_end = {"to", "for", "with", "and", "or", "of", "in", "on", "at", "by", "your", "their", "the", "a", "an", "that", "which"}
    limit = min(6, len(words))
    while limit > 3 and words[limit - 1].lower() in stop_end:
        limit -= 1

    core = " ".join(words[:limit]).strip()
    if core:
        return core

    fb_words = [w.strip(".,!?") for w in fallback_title.split()]
    return " ".join(fb_words[:6])


def extract_callout_points(script_text: str, story_title: str, max_cards: int = 3) -> list[tuple[str, str]]:
    """Trích 2-3 điểm nhấn / con số trọn vẹn ý từ script để làm card xen kẽ giữa các ảnh."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", script_text.strip()) if s.strip()]
    points: list[tuple[str, str]] = []

    scored: list[tuple[int, str]] = []
    for s in sentences:
        score = 0
        if re.search(
            r"(\$\d+|\d+%|\b\d+(?:,\d+)*(?:\.\d+)?\s*(?:million|billion|thousand|hours|minutes|days|tokens|models|apps|widgets)?\b)",
            s,
            flags=re.IGNORECASE,
        ):
            score += 3
        if re.search(
            r"\b(?:AI|API|GPU|LLM|Android|iOS|Google|OpenAI|Apple|Meta|Microsoft|free|instant|zero)\b",
            s,
        ):
            score += 1
        if 4 <= len(s.split()) <= 18:
            score += 1
        scored.append((score, s))

    scored.sort(key=lambda x: x[0], reverse=True)

    for idx, (sc, sent) in enumerate(scored):
        if len(points) >= max_cards:
            break
        if sc == 0 and idx > 0:
            continue

        stat_m = re.search(
            r"(\$\d+(?:\.\d+)?\s*(?:billion|million|B|M)?|\d+(?:\.\d+)?%|\b\d+(?:,\d+)*\s*(?:hours|minutes|tokens|models|widgets|apps)\b)",
            sent,
            flags=re.IGNORECASE,
        )
        tag = stat_m.group(1).upper()[:18] if stat_m else f"KEY POINT 0{len(points) + 1}"

        short_body = _extract_core_callout(sent, story_title)
        if not short_body:
            continue

        pair = (tag, short_body)
        if pair not in points:
            points.append(pair)

    if not points:
        points.append(("KEY INSIGHT", _extract_core_callout(story_title, story_title) or story_title[:50]))

    return points[:max_cards]

def create_callout_card_image(tag_text: str, body_text: str, out_jpg: str, variant: int = 0) -> None:
    """Card đồ họa kiểu tối giản (chỉ 1 badge ngắn + 1 cụm chữ gọn, không viền hộp kiểu slide)."""
    w, h = 1200, 1100
    palettes = [
        ((12, 16, 28), (56, 189, 248), (250, 204, 21)),
        ((15, 20, 30), (45, 212, 191), (248, 250, 252)),
        ((18, 16, 30), (167, 139, 250), (250, 204, 21)),
    ]
    bg_color, accent, highlight = palettes[variant % len(palettes)]

    img = Image.new("RGB", (w, h), bg_color)
    draw = ImageDraw.Draw(img)

    # Vạch nhấn mảnh bên trái thay cho khung box kiểu slide thuyết trình
    draw.rectangle([110, 360, 122, 740], fill=accent)

    tag_font = _load_font(30, bold=True)
    tag_clean = " ".join(tag_text.strip().split()[:3]).upper()
    tb = draw.textbbox((0, 0), tag_clean, font=tag_font)
    badge_w = min(520, (tb[2] - tb[0]) + 36)
    draw.rounded_rectangle([155, 365, 155 + badge_w, 417], radius=10, fill=accent)
    draw.text((173, 373), tag_clean, font=tag_font, fill=(12, 16, 28))

    body_font = _load_font(64, bold=True)
    short_words = [w.strip(".,!?;:—") for w in body_text.split() if w.strip(".,!?;:—")]
    compact_text = " ".join(short_words[:5]) if short_words else body_text[:40]
    lines = _wrap_text_lines(draw, compact_text, body_font, max_w=880, max_lines=3)

    cur_y = 455
    for line in lines:
        cur_x = 155
        for tok in line.split():
            fill_col = highlight if _is_highlight_word(tok) else (248, 250, 252)
            draw.text((cur_x, cur_y), tok, font=body_font, fill=fill_col)
            wb = draw.textbbox((0, 0), tok + " ", font=body_font)
            cur_x += wb[2] - wb[0]
        cur_y += 86

    img.save(out_jpg, "JPEG", quality=92)

# 3. Card đồ họa tối giản (ít giống slide) + lọc URL ảnh lạc đề + nhịp đổi cảnh mượt hơn
def _is_suspect_image_url(img_url: str) -> bool:
    low = img_url.lower()
    suspect_tokens = (
        "bible", "book", "handwrit", "paper", "abuse", "biohazard",
        "cartoon", "comic", "meme", "avatar", "logo-only",
    )
    return any(tok in low for tok in suspect_tokens)

def fetch_article_images(article_url: str, max_images: int = 3) -> list[str]:
    """Lấy tối đa max_images ảnh sát nhất từ bài báo gốc, loại bỏ URL/tỷ lệ nghi vấn."""
    if not article_url or not article_url.startswith("http"):
        return []
    headers = {"User-Agent": "Mozilla/5.0 (compatible; TechNewsBot/1.0)"}
    try:
        resp = requests.get(article_url, headers=headers, timeout=12)
        resp.raise_for_status()
        page_html = resp.text
    except Exception as exc:
        print(f"[WARN] Fetch article HTML failed ({article_url}): {exc}")
        return []

    meta_patterns = [
        r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
        r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']twitter:image["\']',
    ]
    candidates: list[str] = []
    for pat in meta_patterns:
        for m in re.findall(pat, page_html, flags=re.IGNORECASE):
            clean_url = html.unescape(m).strip()
            abs_url = urljoin(article_url, clean_url)
            if abs_url.startswith("http") and abs_url not in candidates and not _is_suspect_image_url(abs_url):
                candidates.append(abs_url)

    saved_paths: list[str] = []
    for idx, img_url in enumerate(candidates, start=1):
        if len(saved_paths) >= max_images:
            break
        raw_path = f"/tmp/article_raw_{idx}"
        final_path = f"/tmp/article_img_{idx}.jpg"
        try:
            r = requests.get(img_url, headers=headers, timeout=15)
            r.raise_for_status()
            with open(raw_path, "wb") as f:
                f.write(r.content)
            with Image.open(raw_path) as im:
                im = im.convert("RGB")
                w, h = im.size
                if w < 600 or h < 340:
                    continue
                im.save(final_path, "JPEG", quality=90)
                saved_paths.append(final_path)
        except Exception as exc:
            print(f"[WARN] Download article image failed ({img_url}): {exc}")
        finally:
            if os.path.exists(raw_path):
                os.remove(raw_path)

    return saved_paths

def create_headline_card(title_text: str, out_png: str) -> None:
    """Tạo card tiêu đề gọn gàng 1000x145 đặt phía trên khung ảnh chính."""
    width, height = 1000, 145
    card = Image.new("RGBA", (width, height), (15, 23, 42, 232))
    draw = ImageDraw.Draw(card)
    draw.rectangle([0, 0, 12, height], fill=(56, 189, 248, 255))

    font = _load_font(38, bold=True)
    lines = _wrap_text_lines(draw, title_text, font, max_w=width - 56, max_lines=2)
    if lines and len(lines[-1]) > 56:
        lines[-1] = lines[-1][:53].rstrip() + "..."

    line_height = 46
    total_text_h = len(lines) * line_height
    y_start = (height - total_text_h) // 2 - 2

    for idx_line, line in enumerate(lines):
        draw.text((34, y_start + idx_line * line_height), line, font=font, fill=(248, 250, 252, 255))

    card.save(out_png, "PNG")


def _build_targeted_queries(visual_hint: str, story_title: str) -> list[str]:
    """Giữ các cụm từ khóa sát nhất với đối tượng/tính năng trong bài."""
    stop_words = {
        "b-roll", "screenshot", "image", "photo", "video", "showing", "with",
        "from", "that", "this", "artificial", "intelligence", "user", "users",
        "thing", "things", "news", "update", "story", "article", "screen",
        "view", "display", "interface", "feature", "features", "new",
    }

    combined = f"{visual_hint} {story_title}".lower()
    model_phrases = re.findall(
        r"\b(?:iphone|pixel|galaxy|macbook|ipad|android|ios|chatgpt|claude|gemini)\s+[a-z0-9-]+\b",
        combined,
    )

    specific_tokens = [
        tok
        for tok in re.findall(r"[a-z0-9]{2,}", f"{visual_hint.lower()} {story_title.lower()}")
        if tok not in stop_words and not tok.isdigit()
    ]

    queries: list[str] = []
    for phrase in model_phrases:
        p = phrase.strip()
        if p and p not in queries:
            queries.append(p)

    vis_tokens = [
        tok
        for tok in re.findall(r"[a-z0-9]{2,}", visual_hint.lower())
        if tok not in stop_words and not tok.isdigit()
    ]
    if len(vis_tokens) >= 2:
        q1 = " ".join(vis_tokens[:3])
        if q1 not in queries:
            queries.append(q1)
    elif len(vis_tokens) == 1 and vis_tokens[0] not in queries:
        queries.append(vis_tokens[0])

    if len(specific_tokens) >= 2:
        q2 = " ".join(specific_tokens[:2])
        if q2 not in queries:
            queries.append(q2)

    for ui_kw in ("widget", "icon", "app", "smartphone"):
        if ui_kw in combined and ui_kw not in " ".join(queries):
            queries.append(ui_kw)

    return queries[:3]


def fetch_unsplash_pool(
    query: str,
    need_count: int = 3,
    story_title: str = "",
) -> list[tuple[str, str]]:
    """Lấy ảnh hiện đại từ Unsplash API."""
    if not UNSPLASH_ACCESS_KEY or need_count <= 0:
        return []

    headers = {"Authorization": f"Client-ID {UNSPLASH_ACCESS_KEY}"}
    search_queries = _build_targeted_queries(query, story_title) or ["smartphone app", "modern technology"]

    results: list[tuple[str, str]] = []
    seen_ids: set[str] = set()

    for q in search_queries:
        if len(results) >= need_count:
            break
        try:
            resp = requests.get(
                "https://api.unsplash.com/search/photos",
                headers=headers,
                params={"query": q, "per_page": 10, "content_filter": "high"},
                timeout=15,
            )
            resp.raise_for_status()
            items = resp.json().get("results") or []
            random.shuffle(items)

            for item in items:
                pid = str(item.get("id") or "")
                if not pid or pid in seen_ids:
                    continue

                raw_tags = [
                    str(t.get("title") or "")
                    for t in (item.get("tags") or [])
                    if isinstance(t, dict)
                ]
                alt_desc = str(item.get("alt_description") or item.get("description") or "")
                tag_tokens = set(re.findall(r"[a-z0-9]+", f"{' '.join(raw_tags)} {alt_desc}".lower()))
                if tag_tokens & BAD_VISUAL_TAGS:
                    continue

                img_url = (item.get("urls") or {}).get("regular") or (item.get("urls") or {}).get("full")
                if not img_url:
                    continue

                raw_img = f"/tmp/us_raw_{pid}.jpg"
                out_jpg = f"/tmp/us_img_{pid}.jpg"
                dl = requests.get(img_url, timeout=20)
                dl.raise_for_status()
                with open(raw_img, "wb") as f:
                    f.write(dl.content)

                with Image.open(raw_img) as im:
                    im = im.convert("RGB")
                    w, h = im.size
                    if w < 520 or h < 280:
                        continue
                    im.save(out_jpg, "JPEG", quality=90)

                if os.path.exists(raw_img):
                    os.remove(raw_img)

                seen_ids.add(pid)
                results.append((out_jpg, "image"))

                dl_loc = (item.get("links") or {}).get("download_location")
                if dl_loc:
                    try:
                        requests.get(dl_loc, headers=headers, timeout=10)
                    except Exception:
                        pass

                if len(results) >= need_count:
                    break
        except Exception as exc:
            print(f"[WARN] Unsplash image fetch failed ({q}): {exc}")

    return results


def fetch_pixabay_pool(
    query: str,
    need_count: int = 3,
    story_title: str = "",
) -> list[tuple[str, str]]:
    """Lấy ảnh dự phòng từ Pixabay; chặn đời cũ/đồ ăn/đời sống/cyborg/vũ trụ."""
    if not PIXABAY_API_KEY or need_count <= 0:
        return []

    search_queries = _build_targeted_queries(query, story_title)
    if not search_queries:
        search_queries = ["smartphone app", "mobile interface"]

    results: list[tuple[str, str]] = []
    seen_ids = set()

    for q in search_queries:
        if len(results) >= need_count:
            break
        try:
            resp = requests.get(
                "https://pixabay.com/api/",
                params={"key": PIXABAY_API_KEY, "q": q, "image_type": "photo", "per_page": 15, "safesearch": "true"},
                timeout=15,
            )
            resp.raise_for_status()
            hits = resp.json().get("hits") or []
            random.shuffle(hits)
            for hit in hits:
                img_id = hit.get("id")
                tags = (hit.get("tags") or "").lower()
                tag_tokens = set(re.findall(r"[a-z0-9]+", tags))
                if img_id in seen_ids or (tag_tokens & BAD_VISUAL_TAGS):
                    continue
                img_url = hit.get("largeImageURL") or hit.get("webformatURL")
                if img_url:
                    dl = requests.get(img_url, timeout=20)
                    dl.raise_for_status()
                    raw_img = f"/tmp/pb_raw_{img_id}.jpg"
                    out_jpg = f"/tmp/pb_img_{img_id}.jpg"
                    with open(raw_img, "wb") as f:
                        f.write(dl.content)
                    with Image.open(raw_img) as im:
                        im = im.convert("RGB")
                        w, h = im.size
                        if w < 520 or h < 280:
                            continue
                        im.save(out_jpg, "JPEG", quality=90)
                    if os.path.exists(raw_img):
                        os.remove(raw_img)
                    seen_ids.add(img_id)
                    results.append((out_jpg, "image"))
                if len(results) >= need_count:
                    break
        except Exception as exc:
            print(f"[WARN] Pixabay image fetch failed ({q}): {exc}")

    return results


def render_image_segment(
    img_path: str,
    seg_duration: float,
    out_seg_mp4: str,
    mode: int = 0,
    card_png: str | None = None,
) -> None:
    """Render phân cảnh 1080x1920 mượt bằng pan/crop an toàn."""
    fps = 25
    d = max(seg_duration, 1.5)

    preset_id = mode % 4
    if preset_id == 0:
        fg_w, fg_h, pos_x, pos_y = 1000, 920, 40, 345
        fg_chain = (
            "scale=1220:1120:force_original_aspect_ratio=increase,setsar=1,"
            f"crop=w={fg_w}:h={fg_h}:x='(iw-{fg_w})*(0.15+0.70*(t/{d:.2f}))':y='(ih-{fg_h})/2',eq=brightness=-0.03[fg]"
        )
    elif preset_id == 1:
        fg_w, fg_h, pos_x, pos_y = 1000, 960, 40, 330
        fg_chain = (
            "scale=1140:1220:force_original_aspect_ratio=increase,setsar=1,"
            f"crop=w={fg_w}:h={fg_h}:x='(iw-{fg_w})/2':y='(ih-{fg_h})*(0.15+0.70*(t/{d:.2f}))',eq=brightness=-0.03[fg]"
        )
    elif preset_id == 2:
        fg_w, fg_h, pos_x, pos_y = 1000, 900, 40, 355
        fg_chain = (
            "scale=1380:1220:force_original_aspect_ratio=increase,setsar=1,"
            f"crop=w={fg_w}:h={fg_h}:x='(iw-{fg_w})*(0.85-0.70*(t/{d:.2f}))':y='(ih-{fg_h})*0.4',eq=brightness=-0.02[fg]"
        )
    else:
        fg_w, fg_h, pos_x, pos_y = 1000, 920, 40, 345
        fg_chain = (
            "scale=1160:1160:force_original_aspect_ratio=increase,setsar=1,"
            f"crop=w={fg_w}:h={fg_h}:x='(iw-{fg_w})/2':y='(ih-{fg_h})*(0.85-0.70*(t/{d:.2f}))',eq=brightness=-0.03[fg]"
        )

    bg_chain = (
        "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
        "boxblur=28:8,eq=brightness=-0.42[bg];"
    )

    if card_png and os.path.exists(card_png):
        filter_complex = (
            f"{bg_chain}"
            f"[0:v]{fg_chain};"
            f"[1:v]scale=1000:145,setsar=1[card];"
            f"[bg][card]overlay=40:155:shortest=1[tmp];"
            f"[tmp][fg]overlay={pos_x}:{pos_y}:shortest=1,fps={fps},format=yuv420p[v]"
        )
        cmd = [
            "ffmpeg",
            "-y",
            "-loop",
            "1",
            "-i",
            img_path,
            "-loop",
            "1",
            "-i",
            card_png,
            "-t",
            f"{d:.2f}",
            "-filter_complex",
            filter_complex,
            "-map",
            "[v]",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-an",
            out_seg_mp4,
        ]
    else:
        filter_complex = (
            f"{bg_chain}"
            f"[0:v]{fg_chain};"
            f"[bg][fg]overlay={pos_x}:{pos_y}:shortest=1,fps={fps},format=yuv420p[v]"
        )
        cmd = [
            "ffmpeg",
            "-y",
            "-loop",
            "1",
            "-i",
            img_path,
            "-t",
            f"{d:.2f}",
            "-filter_complex",
            filter_complex,
            "-map",
            "[v]",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-an",
            out_seg_mp4,
        ]

    subprocess.run(cmd, check=True)

def build_short_video_hybrid(
    mp3_path: str,
    srt_path: str,
    out_mp4: str,
    article_url: str = "",
    visual_hint: str = "modern laptop code editor",
    story_title: str = "AI Tech Update",
    spoken_script: str = "",
) -> None:
    """Đa dạng ảnh tech sạch, tránh lặp chu trình 0-1-2 đều đặn và đổi góc pan/crop rõ rệt."""
    duration = get_audio_duration(mp3_path)
    temp_files: list[str] = []
    segment_mp4s: list[str] = []

    try:
        card_path = "/tmp/headline_card.png"
        create_headline_card(story_title, card_path)
        temp_files.append(card_path)

        photo_pool: list[str] = []
        for p in fetch_article_images(article_url, max_images=2):
            temp_files.append(p)
            photo_pool.append(p)

        # Luôn kéo thêm ảnh stock sạch để tránh pool bị dồn 100% vào logo/chân dung
        fallback_queries = [
            visual_hint,
            "software engineer laptop code screen",
            "modern office workspace monitor desk",
        ]
        for q in fallback_queries:
            if len(photo_pool) >= 4:
                break
            need = 4 - len(photo_pool)
            stock_hits = fetch_unsplash_pool(q, need_count=need, story_title=story_title)
            if len(stock_hits) < need:
                stock_hits.extend(
                    fetch_pixabay_pool(q, need_count=need - len(stock_hits), story_title=story_title)
                )
            for p, _kind in stock_hits:
                if p not in photo_pool:
                    temp_files.append(p)
                    photo_pool.append(p)
                    if len(photo_pool) >= 4:
                        break

        clean_photos = photo_pool[:4]
        if not clean_photos:
            fb_path = "/tmp/fb_0.jpg"
            create_styled_bg_image(fb_path, 0)
            temp_files.append(fb_path)
            clean_photos.append(fb_path)

        # Dùng 5 nhịp cho clip ~30-38s và đảo bước nhảy để không lặp chu trình 0-1-2-0-1-2
        target_segments = 5 if duration >= 22 else 4
        n_photos = len(clean_photos)
        timeline: list[str] = []
        step = 2 if n_photos >= 3 else 1
        cursor = 0
        for i in range(target_segments):
            cand = clean_photos[cursor % n_photos]
            if timeline and cand == timeline[-1] and n_photos > 1:
                cursor += 1
                cand = clean_photos[cursor % n_photos]
            timeline.append(cand)
            cursor += step

        seg_dur = duration / len(timeline)
        seen_count: dict[str, int] = {}

        for i, src_path in enumerate(timeline):
            seg_out = f"/tmp/seg_{i}.mp4"
            repeat_idx = seen_count.get(src_path, 0)
            seen_count[src_path] = repeat_idx + 1
            # Ảnh xuất hiện lần sau đổi hẳn góc/mode để tránh cảm giác lặp tĩnh
            mode_val = i * 3 + repeat_idx * 4 + 1
            render_image_segment(src_path, seg_dur, seg_out, mode=mode_val, card_png=card_path)
            segment_mp4s.append(seg_out)
            temp_files.append(seg_out)

        concat_list = "/tmp/concat_list.txt"
        temp_files.append(concat_list)
        with open(concat_list, "w", encoding="utf-8") as f:
            for seg_file in segment_mp4s:
                f.write(f"file '{seg_file}'\n")

        merged_bg = "/tmp/merged_bg.mp4"
        temp_files.append(merged_bg)
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_list, "-c", "copy", merged_bg],
            check=True,
        )

        if spoken_script.strip():
            ass_path = out_mp4.replace(".mp4", ".ass")
            create_ass_from_script(spoken_script, duration, ass_path, words_per_chunk=3)
            temp_files.append(ass_path)
            escaped_ass = ass_path.replace("\\", "/").replace(":", "\\:")
            sub_filter = f"ass='{escaped_ass}'"
        else:
            escaped_srt = srt_path.replace("\\", "/").replace(":", "\\:")
            sub_filter = (
                f"subtitles='{escaped_srt}':force_style="
                "'FontName=DejaVu Sans,FontSize=15,Bold=1,"
                "PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
                "BorderStyle=1,Outline=2,Shadow=1,Alignment=2,MarginV=85'"
            )
        bgm_file = pick_bgm_file("assets/bgm")
        if bgm_file:
            print(f"[INFO] Mixing BGM: {os.path.basename(bgm_file)}")

        mux_cmd = build_ffmpeg_mux_cmd(
            merged_bg=merged_bg,
            mp3_path=mp3_path,
            sub_filter=sub_filter,
            duration=duration,
            out_mp4=out_mp4,
            bgm_path=bgm_file,
            bgm_volume=0.06,  # chỉnh 0.04 - 0.08 tùy độ to của file nhạc
        )
        subprocess.run(mux_cmd, check=True)
    finally:
        for p in temp_files:
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass

def create_styled_bg_image(out_jpg: str, accent_variant: int = 0) -> None:
    """Tạo ảnh nền tối 1080x1920 dự phòng khi thiếu ảnh/key."""
    base_colors = [(14, 19, 32), (20, 17, 34), (12, 24, 30)]
    bg = base_colors[accent_variant % len(base_colors)]
    img = Image.new("RGB", (1080, 1920), color=bg)
    img = img.filter(ImageFilter.GaussianBlur(radius=2))
    img.save(out_jpg, "JPEG", quality=90)


def send_telegram_video(mp4_path: str, title: str, story_num: int) -> None:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        raise ValueError("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID environment variable.")

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendVideo"
    with open(mp4_path, "rb") as f:
        files = {"video": (os.path.basename(mp4_path), f, "video/mp4")}
        data = {
            "chat_id": TELEGRAM_CHAT_ID,
            "caption": f"Story {story_num} Video: {title[:100]}",
            "supports_streaming": "true",
        }
        resp = requests.post(url, data=data, files=files, timeout=120)
        resp.raise_for_status()


def main() -> None:
    articles = fetch_articles(hours=24, max_items=12)
    if not articles:
        send_telegram_message("AI News Bot: No articles found from RSS feeds today.")
        return

    header = f"AI Tech News & Scripts ({datetime.date.today().isoformat()})\n" + "=" * 32 + "\n\n"
    scripts = generate_scripts_with_gemini(articles)
    send_telegram_message(header + scripts)

    parsed_stories = extract_stories_info(scripts, articles)
    for idx, story in enumerate(parsed_stories, start=1):
        if not (RENDER_ALL_STORIES or idx == 1):
            continue

        title = story["title"]
        spoken_script = story["script"]
        visual_hint = story["visual"]
        source_url = story["source_url"]

        mp3_file = f"/tmp/story_{idx}.mp3"
        srt_file = f"/tmp/story_{idx}.srt"
        mp4_file = f"/tmp/story_{idx}.mp4"
        try:
            generate_mp3(spoken_script, mp3_file, voice=TTS_VOICE)
            duration = get_audio_duration(mp3_file)
            create_srt_from_script(spoken_script, duration, srt_file, words_per_chunk=3)
            build_short_video_hybrid(
                mp3_path=mp3_file,
                srt_path=srt_file,
                out_mp4=mp4_file,
                article_url=source_url,
                visual_hint=visual_hint,
                story_title=title,
                spoken_script=spoken_script,
            )
            send_telegram_video(mp4_file, title=title, story_num=idx)
            time.sleep(0.5)
        except Exception as exc:
            print(f"[WARN] Failed video/send for Story {idx}: {exc}")
        finally:
            for fpath in (mp3_file, srt_file, mp4_file):
                if os.path.exists(fpath):
                    try:
                        os.remove(fpath)
                    except OSError:
                        pass

    print("Successfully generated scripts, videos, and sent to Telegram.")


if __name__ == "__main__":
    main()