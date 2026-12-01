import asyncio
import datetime
from email.utils import parsedate_to_datetime
import glob
import html
from html.parser import HTMLParser
import json
import os
import random
import re
import subprocess
import time
from urllib.parse import urljoin, urlparse
import uuid

import edge_tts
import feedparser
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont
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
    "noodle", "salad", "concert", "stage", "singer", "music", "party", "wedding",
    "robot", "robots", "cyborg", "android-toy", "mascot", "character", "characters",
    "alien", "fantasy", "cartoon", "cartoons", "anime", "cosplay", "comic", "comics",
    "illustration", "illustrations", "3d", "render", "rendering", "cgi", "vector", "clipart",
    "icon", "icons", "graphic", "graphics", "avatar", "avatars", "meme", "memes",
    "coral", "ocean", "underwater", "beach", "bed", "bedroom", "dress",
    "space", "star", "stars", "nebula", "cosmos", "night", "sky",
    "vintage", "retro", "old", "outdated", "note", "note9", "note20", "iphonex",
    "battery", "charging", "charger", "cable", "navigation", "button", "buttons", "keypad",
    "girl", "woman", "man", "model", "portrait", "selfie", "camera", "dslr", "lens", "microphone", "tripod",
    "bible", "book", "books", "page", "pages", "handwriting", "writing", "notebook", "paper",
    "journal", "word", "words", "sign", "signage", "wood", "wall", "walls", "graffiti", "street-art",
    "poster", "abuse", "hazard", "biohazard", "symbol", "radiation", "nuclear", "warning", "skull", "danger",
    "eye", "eyes", "iris", "pupil", "face", "skin", "blur", "abstract", "pattern",
    "perforated", "mesh", "grid", "architecture", "building", "wall", "walls",
    "texture", "background", "backdrop", "glass", "plastic", "starburst",
    "asterisk", "floral", "flower", "pink", "yellow", "neon", "glow",
}

ENTITY_BRAND_CONFLICTS: dict[str, tuple[str, ...]] = {
    "claude": ("chatgpt", "chat.openai.com", "openai", "gpt-4", "gpt-5", "midjourney", "gemini"),
    "anthropic": ("chatgpt", "chat.openai.com", "openai", "gpt-4", "gpt-5", "midjourney", "gemini"),
    "chatgpt": ("claude", "anthropic", "gemini", "midjourney"),
    "openai": ("claude", "anthropic", "gemini", "midjourney"),
    "gemini": ("chatgpt", "chat.openai.com", "claude", "anthropic"),
    "midjourney": ("chatgpt", "chat.openai.com", "claude", "anthropic"),
}

TECH_HIGHLIGHT_WORDS = {
    "ai", "free", "new", "live", "instant", "zero", "unlimited",
    "private", "privacy", "billion", "million", "faster", "first",
    "model", "models", "weights", "open-source", "benchmark", "latency",
    "context", "agent", "agents", "policy", "lawsuit", "security",
    "chip", "chips", "compute", "api", "gpu", "gpus", "llm", "llms",
    "claude", "openai", "chatgpt", "anthropic", "gemini", "sabotage", "guardrails",
}

FRAME_W, FRAME_H = 1080, 1920
# Canvas lớn hơn khung ~8% để lia nhẹ; giữ nhỏ để không phải phóng ảnh quá tay
CANVAS_W, CANVAS_H = 1168, 2076
MAX_ZOOM = 0.04
# Phóng ảnh quá 1.5x sẽ nhòe -> chuyển sang đặt nguyên ảnh giữa nền mờ
MAX_UPSCALE = 1.5

ARTICLE_IMG_SKIP_RE = re.compile(
    r"(?<![a-z])(?:avatars?|authors?|profile|logos?|icons?|favicon|emoji|sprite|badge|headshot|placeholder)(?![a-z])"
)

# Chỉ lấy ảnh bài gốc từ nguồn tự làm ảnh; báo tin tức (TechCrunch, The Verge...) dùng ảnh agency/bản quyền riêng
ARTICLE_IMAGE_DOMAINS = ("huggingface.co",)
# Lưới an toàn: loại ảnh có tên file / alt / chú thích ghi nguồn agency
AGENCY_CREDIT_RE = re.compile(
    r"getty|shutterstock|istock|reuters|alamy|corbis|bloomberg|associated press|\bap photo|\bafp\b|\bepa\b",
    flags=re.IGNORECASE,
)


def _make_run_id() -> str:
    return f"{os.getpid()}_{uuid.uuid4().hex[:8]}"


def _safe_remove(path: str | None) -> None:
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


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
            "22",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-shortest",
            out_mp4,
        ]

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
        "22",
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
You are a sharp, conversational US/EU tech creator making 35-42 second vertical videos (MKBHD meets Fireship—natural spoken rhythm, zero newsroom stiffness).
Pick the TOP 3 most impactful or intriguing AI stories from the articles below.

CORE WRITING RULES:
1. Hook (~3s): Open immediately with a concrete user/developer pain point, sharp conflict, or real incident—never a stiff headline summary.
2. Body: Cover what happened/was claimed and how the company or key players responded, using plain spoken English and natural contractions.
3. Ending: Close with ONE concrete, practical takeaway or workflow move for developers or users (e.g., when to test/switch models, how to handle rate limits/guardrails, or what changes day-to-day). Do NOT end with a question or grand sweeping clichés.
4. Pacing & visuals: Keep each script around 85-105 words with no emojis, symbols, or parentheses. Provide 4 distinct real-world photography/scene cues (VISUAL_1 to VISUAL_4) matching the exact brand/tool and progressing across the story arc (hook, incident, response, practical takeaway).
5. On-screen key facts: Provide 1-2 KEY_FACT lines (never more than 2). Each is a short text card of max 8 words stating one concrete fact or number that the articles actually report. No hype, no questions, no emojis, and do not repeat the title.

EXAMPLE OF TONE & STRUCTURE:
TITLE: Devs Say Guardrails Are Breaking Code Reviews
SCRIPT:
Devs are complaining that aggressive safety filters are turning routine code reviews into a brick wall. Several users reported getting false refusals on security and auth snippets this week. The vendor says it's tuning classifiers to cut false positives while keeping abuse blocks intact. If you hit a false block today, split the prompt around the sensitive snippet or run a local check before shipping.
VISUAL_1: Well-lit developer desk with dual monitors showing code and terminal
VISUAL_2: Close-up of hands typing on mechanical keyboard in bright studio
VISUAL_3: Modern software engineering office team discussing screen at desk
VISUAL_4: Laptop on clean wooden desk showing documentation and code diff
KEY_FACT_1: False refusals hit security and auth snippets
KEY_FACT_2: Vendor is retuning its safety classifiers
SOURCE: https://example.com/post

STRICT FORMATTING RULES:
- No intro or outro text. No Markdown symbols (*, **, #, ---, `). Plain text only.
- Use this exact template for STORY 1, STORY 2, and STORY 3:

STORY 1
TITLE: <Under 55 characters, clear and non-clickbait>

SCRIPT:
<Spoken script ready for TTS>

VISUAL_1: <Hook scene>
VISUAL_2: <Incident/claim scene>
VISUAL_3: <Response/update scene>
VISUAL_4: <Practical workflow/takeaway scene>
KEY_FACT_1: <Short on-screen fact, max 8 words>
KEY_FACT_2: <Optional second fact, max 8 words>
SOURCE: <Source URL>

Articles:
{articles_payload}
""".strip()

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.55,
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


def _is_highlight_word(word: str) -> bool:
    clean = re.sub(r"[^\w$%.-]", "", word)
    if not clean:
        return False
    if re.search(r"[\d$%]", clean):
        return True
    if clean.isupper() and len(clean) >= 2:
        return True
    return clean.lower() in TECH_HIGHLIGHT_WORDS


def _build_timed_chunks(script_text: str, duration: float, words_per_chunk: int = 3) -> list[tuple[float, float, list[str]]]:
    words = [w.strip() for w in script_text.strip().split() if w.strip()]
    if not words:
        return []

    raw_chunks = [words[i : i + words_per_chunk] for i in range(0, len(words), words_per_chunk)]
    weights = []
    for ch in raw_chunks:
        char_len = sum(max(len(re.sub(r"[^\w]", "", w)), 2) for w in ch)
        pause_bonus = 2.0 if re.search(r"[.!?]$", ch[-1]) else 0.0
        weights.append(char_len + pause_bonus)

    total_w = sum(weights) or float(len(raw_chunks))
    timed: list[tuple[float, float, list[str]]] = []
    elapsed = 0.0
    for idx, (ch_words, w) in enumerate(zip(raw_chunks, weights), start=1):
        seg_dur = duration * (w / total_w)
        start_t = elapsed
        end_t = duration if idx == len(raw_chunks) else elapsed + seg_dur
        elapsed = end_t
        timed.append((start_t, end_t, ch_words))
    return timed


def _sanitize_ass_token(tok: str) -> str:
    cleaned = re.sub(r"[\r\n]+", " ", tok).strip()
    cleaned = cleaned.replace("{", "(").replace("}", ")").replace("\\", "/")
    return cleaned


def _write_ass_from_timed_chunks(timed_chunks: list[tuple[float, float, list[str]]], ass_path: str) -> None:
    if not timed_chunks:
        return
    header = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,DejaVu Sans,52,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,"
        "-1,0,0,0,100,100,0,0,1,3,2,2,70,70,150,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events = []
    for start_t, end_t, c_words in timed_chunks:
        tokens = []
        for raw_w in c_words:
            tok = _sanitize_ass_token(raw_w)
            if not tok:
                continue
            if _is_highlight_word(tok):
                tokens.append(f"{{\\c&H0000FFFF&}}{tok}{{\\c&H00FFFFFF&}}")
            else:
                tokens.append(tok)
        if tokens:
            events.append(f"Dialogue: 0,{_format_ass_time(start_t)},{_format_ass_time(end_t)},Default,,0,0,0,,{' '.join(tokens)}")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(events) + "\n")


def create_ass_from_script(
    script_text: str,
    duration: float,
    ass_path: str,
    words_per_chunk: int = 3,
    word_timings: list[tuple[float, float, str]] | None = None,
) -> None:
    if word_timings:
        timed_chunks: list[tuple[float, float, list[str]]] = []
        for i in range(0, len(word_timings), words_per_chunk):
            group = word_timings[i : i + words_per_chunk]
            start_t = group[0][0]
            end_t = group[-1][1]
            if i + words_per_chunk < len(word_timings):
                next_start = word_timings[i + words_per_chunk][0]
                end_t = max(end_t, min(next_start, end_t + 0.12))
            else:
                end_t = max(end_t, min(duration, end_t + 0.25))
            timed_chunks.append((start_t, end_t, [g[2] for g in group]))
        _write_ass_from_timed_chunks(timed_chunks, ass_path)
        return

    timed_chunks = _build_timed_chunks(script_text, duration, words_per_chunk=words_per_chunk)
    _write_ass_from_timed_chunks(timed_chunks, ass_path)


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
            r"^SCRIPT:[ \t]*\r?\n?(.*?)(?=^\s*(?:VISUAL(?:_\d+)?|KEY_FACT(?:_\d+)?|SOURCE|STORY\s+\d+)\b|\Z)",
            block,
            flags=re.MULTILINE | re.DOTALL,
        )
        script_body = ""
        if script_match:
            script_body = script_match.group(1).strip()
            script_body = re.sub(r"\n+", " ", script_body)
            script_body = re.sub(r"\s{2,}", " ", script_body).strip()

        visual_list = [
            m.group(1).strip()
            for m in re.finditer(r"^VISUAL(?:_\d+)?:\s*(.+)$", block, flags=re.MULTILINE)
            if m.group(1).strip()
        ]
        visual_hint = visual_list[0] if visual_list else title
        key_facts = [
            m.group(1).strip()
            for m in re.finditer(r"^KEY_FACT(?:_\d+)?:\s*(.+)$", block, flags=re.MULTILINE)
            if m.group(1).strip()
        ][:2]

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
                    "visuals": visual_list,
                    "key_facts": key_facts,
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
        r"\bGPUs\b": "G P U s",
        r"\bAPI\b": "A P I",
        r"\bAPIs\b": "A P I s",
        r"\bLLM\b": "L L M",
        r"\bLLMs\b": "L L M s",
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
) -> list[tuple[float, float, str]]:
    """Tổng hợp giọng nói MP3 và thu thập mốc thời gian từng từ (WordBoundary) để sync phụ đề tuyệt đối."""
    natural_text = prepare_text_for_tts(text)
    communicate = edge_tts.Communicate(
        text=natural_text,
        voice=voice,
        rate=rate,
        pitch=pitch,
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


def generate_mp3(text: str, output_path: str, voice: str = TTS_VOICE) -> list[tuple[float, float, str]]:
    parent = os.path.dirname(output_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    return asyncio.run(_synth_mp3_async(text, output_path, voice))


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


def _wrap_text_lines(draw: ImageDraw.ImageDraw, text: str, font, max_w: int, max_lines: int = 2) -> list[str]:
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


def _is_suspect_image_url(img_url_or_text: str, story_context: str = "") -> bool:
    low = (img_url_or_text or "").lower()
    suspect_tokens = (
        "bible", "book", "handwrit", "paper", "abuse", "biohazard", "radiation",
        "nuclear", "warning", "cartoon", "comic", "meme", "avatar", "logo-only",
        "illustration", "vector", "3d-render", "3d_render", "clipart", "mascot", "robot",
        "graffiti", "street-art", "poster", "signage", "bio-hazard", "hazard-symbol",
    )
    if any(tok in low for tok in suspect_tokens):
        return True

    ctx_low = story_context.lower()
    for entity, forbidden_list in ENTITY_BRAND_CONFLICTS.items():
        if re.search(rf"\b{re.escape(entity)}\b", ctx_low):
            if any(bad in low for bad in forbidden_list):
                return True

    return False


def _has_bad_visual_tag(tags_or_text: str) -> bool:
    tokens = set(re.findall(r"[a-z0-9-]+", (tags_or_text or "").lower()))
    return bool(tokens & BAD_VISUAL_TAGS)


def _largest_srcset(srcset: str) -> str:
    best_url, best_size = "", -1.0
    for cand in re.split(r",\s+", srcset.strip()):
        bits = cand.split()
        if not bits:
            continue
        try:
            size = float(bits[1][:-1]) if len(bits) > 1 else 1.0
        except ValueError:
            size = 0.0
        if size > best_size:
            best_url, best_size = bits[0], size
    return best_url


class _ArticleImageParser(HTMLParser):
    """Gom ảnh trong phần thân bài viết, bỏ ảnh tác giả / bài liên quan / quảng cáo."""

    CONTENT_HINTS = (
        "entry-content", "entry-body", "post-content", "article-body",
        "article-content", "blog-content", "story-body",
    )
    SKIP_HINTS = (
        "recirc", "related", "author", "byline", "sidebar", "rail",
        "footer", "newsletter", "comment", "promo", "advert",
    )
    VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[tuple[str, str, str]] = []
        self._found: list[tuple[str, str, int]] = []
        self._figure_stack: list[int] = []
        self._figure_count = 0
        self._captions: dict[int, str] = {}

    @property
    def images(self) -> list[tuple[str, str]]:
        """(src, credit text = alt + chú thích của <figure> chứa ảnh)."""
        return [(src, f"{alt} {self._captions.get(fig, '')}".strip()) for src, alt, fig in self._found]

    def handle_starttag(self, tag, attrs):
        attr = {k: (v or "") for k, v in attrs}
        if tag == "figure":
            self._figure_count += 1
            self._figure_stack.append(self._figure_count)
        if tag == "img":
            self._collect(attr)
        elif tag not in self.VOID_TAGS:
            self.stack.append((tag, attr.get("class", "").lower(), attr.get("href", "")))

    def handle_endtag(self, tag):
        if tag == "figure" and self._figure_stack:
            self._figure_stack.pop()
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if self._figure_stack and any(tag == "figcaption" for tag, _cls, _href in self.stack):
            fig = self._figure_stack[-1]
            self._captions[fig] = f"{self._captions.get(fig, '')} {data}"

    def _collect(self, attr: dict[str, str]) -> None:
        classes = " ".join(cls for _tag, cls, _href in self.stack)
        if not any(h in classes for h in self.CONTENT_HINTS) or any(h in classes for h in self.SKIP_HINTS):
            return
        # <aside> trong thân bài thường là khung tác giả / bài đọc thêm
        if any(tag == "aside" for tag, _cls, _href in self.stack):
            return
        link = next((href for tag, _cls, href in reversed(self.stack) if tag == "a" and href), "")
        # Ảnh bọc link sang trang khác thường là thumbnail bài liên quan
        if link and not re.search(r"\.(?:jpe?g|png|webp)(?:\?|$)", link, flags=re.IGNORECASE):
            return
        src = (
            _largest_srcset(attr.get("srcset") or attr.get("data-srcset") or "")
            or attr.get("data-src")
            or attr.get("data-lazy-src")
            or attr.get("src")
            or ""
        )
        if src and not src.startswith("data:"):
            fig = self._figure_stack[-1] if self._figure_stack else 0
            self._found.append((src.strip(), f"{attr.get('alt', '')} {attr.get('title', '')}", fig))


def fetch_article_images(article_url: str, max_images: int = 2, story_context: str = "") -> list[str]:
    """Lấy toàn bộ ảnh của bài báo gốc (ảnh đại diện + ảnh trong thân bài), loại ảnh tác giả/logo/bài liên quan."""
    if not article_url or not article_url.startswith("http"):
        return []
    host = urlparse(article_url).netloc.lower()
    if not any(host == d or host.endswith(f".{d}") for d in ARTICLE_IMAGE_DOMAINS):
        print(f"[INFO] Skip article images from {host}: not a first-party image source")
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
    raw_candidates: list[tuple[str, str]] = []
    for pat in meta_patterns:
        raw_candidates.extend((m, "") for m in re.findall(pat, page_html, flags=re.IGNORECASE))
    parser = _ArticleImageParser()
    try:
        parser.feed(page_html)
    except Exception as exc:
        print(f"[WARN] Parse article HTML failed ({article_url}): {exc}")
    raw_candidates.extend(parser.images)

    candidates: list[str] = []
    for raw, credit in raw_candidates:
        abs_url = urljoin(article_url, html.unescape(raw).strip())
        if AGENCY_CREDIT_RE.search(f"{abs_url} {credit}"):
            continue
        # WordPress (TechCrunch, The Verge): bỏ tham số resize/crop để lấy ảnh gốc độ phân giải cao
        if "/wp-content/uploads/" in abs_url:
            abs_url = abs_url.split("?", 1)[0]
        low = abs_url.lower()
        if (
            abs_url.startswith("http")
            and abs_url not in candidates
            and not low.split("?", 1)[0].endswith(".svg")
            and not ARTICLE_IMG_SKIP_RE.search(low)
            and not _is_suspect_image_url(abs_url, story_context=story_context)
        ):
            candidates.append(abs_url)

    run_id = _make_run_id()
    saved_paths: list[str] = []
    for idx, img_url in enumerate(candidates, start=1):
        if len(saved_paths) >= max_images:
            break
        raw_path = f"/tmp/article_raw_{run_id}_{idx}"
        final_path = f"/tmp/article_img_{run_id}_{idx}.jpg"
        try:
            r = requests.get(img_url, headers=headers, timeout=15)
            r.raise_for_status()
            with open(raw_path, "wb") as f:
                f.write(r.content)
            with Image.open(raw_path) as im:
                im = im.convert("RGB")
                w, h = im.size
                if w < 640 or h < 360:
                    _safe_remove(final_path)
                    continue
                ratio = max(w / h, h / w)
                if ratio > 2.4:
                    _safe_remove(final_path)
                    continue
                im.thumbnail((2600, 2600))
                if _is_low_detail_or_blank(_displayed_region(im)):
                    continue
                im.save(final_path, "JPEG", quality=90)
                saved_paths.append(final_path)
        except Exception as exc:
            print(f"[WARN] Download article image failed ({img_url}): {exc}")
            _safe_remove(final_path)
        finally:
            _safe_remove(raw_path)

    return saved_paths
def create_headline_card(title_text: str, out_png: str) -> None:
    """Tạo header tiêu đề gọn gàng 960x104, dư padding phải để dễ đọc."""
    width, height = 960, 104
    card = Image.new("RGBA", (width, height), (15, 23, 42, 215))
    draw = ImageDraw.Draw(card)
    draw.rectangle([0, 0, 10, height], fill=(56, 189, 248, 255))

    short_title = re.sub(r"\s+", " ", title_text).strip()
    if len(short_title) > 34:
        trimmed = short_title[:34].rsplit(" ", 1)[0].strip(" :?-—")
        short_title = trimmed or short_title[:32].rstrip() + "..."

    font = _load_font(30, bold=True)
    lines = _wrap_text_lines(draw, short_title, font, max_w=width - 72, max_lines=2)

    line_height = 36
    total_text_h = len(lines) * line_height
    y_start = (height - total_text_h) // 2 - 1

    for idx_line, line in enumerate(lines):
        draw.text((30, y_start + idx_line * line_height), line, font=font, fill=(248, 250, 252, 255))

    card.save(out_png, "PNG")


def create_fact_card(fact_text: str, out_jpg: str, bg_path: str | None = None) -> None:
    """Card chữ key fact cỡ canvas: nền ảnh mờ tối, chữ lớn, số/từ khóa tô vàng giống phụ đề."""
    w, h = CANVAS_W, CANVAS_H
    bg = None
    if bg_path and os.path.exists(bg_path):
        try:
            with Image.open(bg_path) as im:
                src = im.convert("RGB")
            scale = max(w / src.width, h / src.height)
            src = src.resize((max(int(src.width * scale), w), max(int(src.height * scale), h)))
            left, top = (src.width - w) // 2, (src.height - h) // 2
            bg = src.crop((left, top, left + w, top + h))
        except Exception:
            bg = None
    if bg is None:
        bg = Image.new("RGB", (w, h), (15, 23, 42))
    bg = ImageEnhance.Brightness(bg.filter(ImageFilter.GaussianBlur(radius=30))).enhance(0.35)
    draw = ImageDraw.Draw(bg)

    # Chữ nằm trong vùng giữa an toàn, không bị mất khi lia/zoom
    font = _load_font(84, bold=True)
    text_x, bar_x = 170, 140
    lines = _wrap_text_lines(draw, fact_text, font, max_w=w - text_x - bar_x, max_lines=4)
    line_h = 110
    block_h = len(lines) * line_h
    y0 = (h - block_h) // 2
    draw.rectangle([bar_x, y0 - 10, bar_x + 12, y0 + block_h], fill=(56, 189, 248))
    for idx_line, line in enumerate(lines):
        x = text_x
        for word in line.split():
            color = (255, 255, 0) if _is_highlight_word(word) else (248, 250, 252)
            draw.text((x, y0 + idx_line * line_h), word, font=font, fill=color)
            x += draw.textlength(f"{word} ", font=font)

    bg.save(out_jpg, "JPEG", quality=92)

def _build_targeted_queries(visual_hint: str, story_title: str, story_context: str = "") -> list[str]:
    """Tạo truy vấn ảnh chụp công nghệ thực tế, đa dạng bối cảnh (laptop, code, workspace, phần cứng)."""
    ctx_low = f"{visual_hint} {story_title} {story_context}".lower()
    blocked_brands: set[str] = set()
    for entity, forbidden_list in ENTITY_BRAND_CONFLICTS.items():
        if re.search(rf"\b{re.escape(entity)}\b", ctx_low):
            blocked_brands.update(forbidden_list)

    stop_words = {
        "b-roll", "screenshot", "image", "photo", "video", "showing", "with",
        "from", "that", "this", "artificial", "intelligence", "user", "users",
        "thing", "things", "news", "update", "story", "article",
        "view", "feature", "features", "new", "ai", "not",
        "claude", "anthropic", "chatgpt", "openai", "gemini",
    }

    tokens = [
        tok
        for tok in re.findall(r"[a-z0-9]{2,}", f"{visual_hint.lower()} {story_title.lower()}")
        if tok not in stop_words
        and tok not in BAD_VISUAL_TAGS
        and not any(tok.startswith(b) for b in blocked_brands)
        and not tok.isdigit()
    ]

    queries: list[str] = []
    if len(tokens) >= 2:
        queries.append(" ".join(tokens[:4]))
    queries.extend([
        "software developer programming laptop code screen",
        "modern computer monitor workspace desk",
        "mechanical keyboard typing desk setup",
        "data center server hardware network",
    ])

    deduped: list[str] = []
    for q in queries:
        q_clean = re.sub(r"\s+", " ", q).strip()
        if q_clean and q_clean not in deduped:
            deduped.append(q_clean)
    return deduped


from PIL import ImageStat

def _is_low_detail_or_blank(img: Image.Image) -> bool:
    """Loại ảnh gần như trắng/sáng trơn hoặc quá bệt, thiếu chi tiết chủ thể."""
    thumb = img.convert("RGB").resize((160, 160))
    stat = ImageStat.Stat(thumb)
    mean_luma = sum(stat.mean) / 3.0
    mean_std = sum(stat.stddev) / 3.0
    # Ảnh quá sáng gần trắng (> 232) hoặc quá thiếu tương phản (< 24) dễ ra mảng trơn khi crop
    return mean_luma > 232.0 or mean_std < 24.0


def _use_full_frame(img_w: int, img_h: int) -> bool:
    """Phủ kín khung 9:16 chỉ khi không phải phóng ảnh quá MAX_UPSCALE (tránh nhòe)."""
    cover = max(CANVAS_W / img_w, CANVAS_H / img_h) * (1 + MAX_ZOOM)
    return cover <= MAX_UPSCALE


def _displayed_region(img: Image.Image) -> Image.Image:
    """Vùng ảnh thực sự lên hình: phần giữa 9:16 khi phủ kín khung, cả ảnh khi đặt trên nền mờ."""
    w, h = img.size
    if not _use_full_frame(w, h):
        return img
    crop_w = min(w, round(h * FRAME_W / FRAME_H))
    crop_h = min(h, round(w * FRAME_H / FRAME_W))
    left, top = (w - crop_w) // 2, (h - crop_h) // 2
    return img.crop((left, top, left + crop_w, top + crop_h))


def _image_dhash(img: Image.Image) -> int:
    px = list(img.convert("L").resize((9, 8)).getdata())
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | int(px[row * 9 + col] > px[row * 9 + col + 1])
    return bits


def _accept_photo(path: str, seen_hashes: list[int]) -> bool:
    """Loại ảnh trắng/bệt ở vùng lên hình và ảnh trùng (cùng ảnh khác kích thước/nguồn)."""
    try:
        with Image.open(path) as im:
            im = im.convert("RGB")
            if _is_low_detail_or_blank(_displayed_region(im)):
                return False
            img_hash = _image_dhash(im)
    except Exception:
        return False
    if any(bin(img_hash ^ s).count("1") <= 6 for s in seen_hashes):
        return False
    seen_hashes.append(img_hash)
    return True


def fetch_unsplash_pool(query: str, need_count: int = 3, story_context: str = "", run_id: str = "") -> list[tuple[str, str]]:
    if not UNSPLASH_ACCESS_KEY or need_count <= 0:
        return []
    rid = run_id or _make_run_id()
    try:
        resp = requests.get(
            "https://api.unsplash.com/search/photos",
            params={"query": query, "per_page": 12, "orientation": "portrait"},
            headers={"Authorization": f"Client-ID {UNSPLASH_ACCESS_KEY}"},
            timeout=15,
        )
        resp.raise_for_status()
        results = resp.json().get("results") or []
    except Exception as exc:
        print(f"[WARN] Unsplash search failed ({query}): {exc}")
        return []

    out: list[tuple[str, str]] = []
    for item in results:
        if len(out) >= need_count:
            break
        desc = " ".join(
            str(x or "")
            for x in [
                item.get("description"),
                item.get("alt_description"),
                " ".join(t.get("title", "") for t in (item.get("tags") or []) if isinstance(t, dict)),
            ]
        )
        if _has_bad_visual_tag(desc) or _is_suspect_image_url(desc, story_context=story_context):
            continue
        urls = item.get("urls") or {}
        raw_url = urls.get("raw") or ""
        # Ảnh dọc ~2400px để phủ khung 9:16 mà không phải phóng to
        if raw_url:
            img_url = f"{raw_url}{'&' if '?' in raw_url else '?'}fm=jpg&q=85&h=2400&fit=max"
        else:
            img_url = urls.get("regular") or urls.get("full")
        if not img_url or _is_suspect_image_url(img_url, story_context=story_context):
            continue
        out_path = f"/tmp/unsp_{rid}_{uuid.uuid4().hex[:8]}.jpg"
        try:
            r = requests.get(img_url, timeout=15)
            r.raise_for_status()
            with open(out_path, "wb") as f:
                f.write(r.content)
            with Image.open(out_path) as im:
                im.convert("RGB").save(out_path, "JPEG", quality=90)
            out.append((out_path, "unsplash"))
        except Exception:
            _safe_remove(out_path)
    return out


def fetch_pixabay_pool(query: str, need_count: int = 3, story_context: str = "", run_id: str = "") -> list[tuple[str, str]]:
    if not PIXABAY_API_KEY or need_count <= 0:
        return []
    rid = run_id or _make_run_id()
    try:
        resp = requests.get(
            "https://pixabay.com/api/",
            params={
                "key": PIXABAY_API_KEY,
                "q": query,
                "image_type": "photo",
                "orientation": "vertical",
                "per_page": 12,
                "safesearch": "true",
            },
            timeout=15,
        )
        resp.raise_for_status()
        hits = resp.json().get("hits") or []
    except Exception as exc:
        print(f"[WARN] Pixabay search failed ({query}): {exc}")
        return []

    out: list[tuple[str, str]] = []
    for hit in hits:
        if len(out) >= need_count:
            break
        if str(hit.get("type", "photo")).lower() != "photo":
            continue
        tags = str(hit.get("tags") or "")
        img_url = hit.get("largeImageURL") or hit.get("webformatURL")
        if _has_bad_visual_tag(tags) or _is_suspect_image_url(f"{tags} {img_url}", story_context=story_context):
            continue
        if not img_url:
            continue
        out_path = f"/tmp/pix_{rid}_{uuid.uuid4().hex[:8]}.jpg"
        try:
            r = requests.get(img_url, timeout=15)
            r.raise_for_status()
            with open(out_path, "wb") as f:
                f.write(r.content)
            with Image.open(out_path) as im:
                im.convert("RGB").save(out_path, "JPEG", quality=90)
            out.append((out_path, "pixabay"))
        except Exception:
            _safe_remove(out_path)
    return out


def create_styled_bg_image(out_jpg: str, variant: int = 0) -> None:
    w, h = 1280, 720
    palettes = [
        ((15, 23, 42), (30, 58, 138), (56, 189, 248)),
        ((17, 24, 39), (19, 78, 74), (45, 212, 191)),
        ((24, 24, 27), (67, 56, 202), (167, 139, 250)),
    ]
    c0, c1, accent = palettes[variant % len(palettes)]
    img = Image.new("RGB", (w, h), c0)
    draw = ImageDraw.Draw(img)
    for y in range(h):
        t = y / max(h - 1, 1)
        r = int(c0[0] * (1 - t) + c1[0] * t)
        g = int(c0[1] * (1 - t) + c1[1] * t)
        b = int(c0[2] * (1 - t) + c1[2] * t)
        draw.line([(0, y), (w, y)], fill=(r, g, b))
    draw.ellipse([w - 360, -120, w + 120, 360], fill=accent)
    img = img.filter(ImageFilter.GaussianBlur(radius=18))
    img.save(out_jpg, "JPEG", quality=90)

def render_image_segment(
    src_path: str,
    seg_dur: float,
    out_mp4: str,
    mode: int = 0,
    card_png: str | None = None,
    show_header: bool = True,
) -> None:
    """Render 1 phân cảnh 1080x1920 với chuyển động pan/zoom mượt, không đứng hình."""
    w, h = FRAME_W, FRAME_H
    # Canvas lớn hơn khung 1080x1920 để lia/zoom thoải mái mà không lộ viền
    can_w, can_h = CANVAS_W, CANVAS_H
    max_x = can_w - w
    max_y = can_h - h
    frames = max(int(round(seg_dur * 30)), 1)
    denom = max(frames - 1, 1)
    with Image.open(src_path) as im:
        img_w, img_h = im.size

    motion_idx = mode % 4
    if motion_idx == 0:
        # Lia chậm từ trái sang phải + zoom nhẹ dần vào
        x_expr = f"({max_x})*n/{denom}"
        y_expr = f"{int(max_y * 0.30)}"
        zoom_expr = f"1.00+{MAX_ZOOM}*n/{denom}"
    elif motion_idx == 1:
        # Lia chậm từ phải sang trái + zoom nhẹ dần vào
        x_expr = f"({max_x})*(1-n/{denom})"
        y_expr = f"{int(max_y * 0.45)}"
        zoom_expr = f"1.00+{MAX_ZOOM}*n/{denom}"
    elif motion_idx == 2:
        # Lia chéo nhẹ từ trên-trái xuống dưới-phải + zoom nhẹ ra
        x_expr = f"({max_x})*n/{denom}"
        y_expr = f"({max_y})*(0.25+0.25*n/{denom})"
        zoom_expr = f"{1 + MAX_ZOOM}-{MAX_ZOOM}*n/{denom}"
    else:
        # Lia chéo ngược từ dưới-phải lên trên-trái + zoom nhẹ vào
        x_expr = f"({max_x})*(1-n/{denom})"
        y_expr = f"({max_y})*(0.50-0.25*n/{denom})"
        zoom_expr = f"1.00+{MAX_ZOOM}*n/{denom}"

    zoom_chain = f"scale='iw*({zoom_expr})':'ih*({zoom_expr})':eval=frame:flags=lanczos"
    if _use_full_frame(img_w, img_h):
        # Phủ kín khung: canh giữa ảnh trước, rồi mới lia trong biên canvas
        bg_chain = (
            f"[0:v]scale={can_w}:{can_h}:force_original_aspect_ratio=increase,"
            f"crop={can_w}:{can_h},"
            f"crop={w}:{h}:x='{x_expr}':y='{y_expr}',"
            f"{zoom_chain},"
            f"crop={w}:{h}:x='(iw-{w})/2':y='(ih-{h})/2',setsar=1"
        )
    else:
        # Ảnh nhỏ/ngang: phóng tối đa MAX_UPSCALE cho khỏi nhòe, đặt giữa nền mờ
        fit = min(w / img_w, h / img_h, MAX_UPSCALE)
        fg_w = max(int(img_w * fit) // 2 * 2, 2)
        fg_h = max(int(img_h * fit) // 2 * 2, 2)
        # Nền mờ tối đi (x0.4) để ảnh nền trắng (biểu đồ, screenshot) không thành khung trắng trơn
        bg_chain = (
            f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h},boxblur=24:4,colorchannelmixer=rr=0.4:gg=0.4:bb=0.4[bg];"
            f"[0:v]scale={fg_w}:{fg_h}:flags=lanczos,{zoom_chain}[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2:shortest=1,setsar=1"
        )

    if show_header and card_png and os.path.exists(card_png):
        vf = f"{bg_chain}[base];[1:v]scale=960:-1[hdr];[base][hdr]overlay=(W-w)/2:86[vout]"
        cmd = [
            "ffmpeg",
            "-y",
            "-loop",
            "1",
            "-i",
            src_path,
            "-loop",
            "1",
            "-i",
            card_png,
            "-filter_complex",
            vf,
            "-map",
            "[vout]",
            "-t",
            f"{seg_dur:.3f}",
            "-r",
            "30",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "22",
            "-pix_fmt",
            "yuv420p",
            out_mp4,
        ]
    else:
        vf = f"{bg_chain}[vout]"
        cmd = [
            "ffmpeg",
            "-y",
            "-loop",
            "1",
            "-i",
            src_path,
            "-filter_complex",
            vf,
            "-map",
            "[vout]",
            "-t",
            f"{seg_dur:.3f}",
            "-r",
            "30",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "22",
            "-pix_fmt",
            "yuv420p",
            out_mp4,
        ]

    subprocess.run(cmd, check=True)


def build_short_video_hybrid(
    mp3_path: str,
    srt_path: str,
    out_mp4: str,
    article_url: str = "",
    visual_hint: str = "modern laptop code editor",
    visuals: list[str] | None = None,
    story_title: str = "AI Tech Update",
    spoken_script: str = "",
    word_timings: list[tuple[float, float, str]] | None = None,
    key_facts: list[str] | None = None,
) -> None:
    """Visual theo từng nhịp chuyện, cắt ~3.8-4.5s/shot, đổi góc rõ khi lặp + phụ đề WordBoundary + BGM nhỏ."""
    out_dir = os.path.dirname(out_mp4)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    run_id = _make_run_id()
    duration = get_audio_duration(mp3_path)
    scene_hints = [v.strip() for v in (visuals or []) if v and v.strip()] or [visual_hint]
    story_context = f"{story_title} {' '.join(scene_hints)} {spoken_script}"
    temp_files: list[str] = []
    segment_mp4s: list[str] = []

    try:
        card_path = f"/tmp/headline_card_{run_id}.png"
        create_headline_card(story_title, card_path)
        temp_files.append(card_path)
        controversial_kw = {
            "sabotage", "threat", "warning", "backlash", "accuse", "accused",
            "controversy", "lawsuit", "ban", "risk", "danger", "attack",
        }
        ctx_tokens = set(re.findall(r"[a-z0-9-]+", story_context.lower()))
        is_controversial = bool(ctx_tokens & controversial_kw)

        photo_pool: list[str] = []
        seen_hashes: list[int] = []

        # Nhịp ~3.5 - 4.2s mỗi shot để clip ~35-40s có 9-10 shot chuyển động liên tục
        if duration >= 36:
            target_segments = 10
        elif duration >= 28:
            target_segments = 8
        else:
            target_segments = 7
        facts = [f.strip() for f in (key_facts or []) if f and f.strip()][:2]
        photo_segments = target_segments - len(facts)

        # Ưu tiên toàn bộ ảnh của bài báo gốc (đúng nội dung câu chuyện); tải dư vì og/twitter/thân bài hay trùng ảnh
        for p in fetch_article_images(article_url, max_images=photo_segments * 2, story_context=story_context):
            temp_files.append(p)
            if _accept_photo(p, seen_hashes):
                photo_pool.append(p)
        print(f"[INFO] Article images: {len(photo_pool)}")

        # Bù thêm ảnh thực tế gắn với coding / laptop / workspace / màn hình / hạ tầng
        dev_visual_queries = [
            "laptop code editor screen",
            "developer desk monitor coding",
            "computer keyboard workspace",
            "software engineer laptop office",
            "server rack data center",
            "coding terminal screen",
            "minimalist desk laptop coffee",
            "engineer typing laptop desk",
        ]
        # Từ chỉ góc máy/ánh sáng ("close up", "well lit") làm query trả về ảnh trừu tượng
        query_stop_words = {
            "show", "showing", "shows", "with", "from", "the", "and", "for", "over", "into", "while",
            "close", "closeup", "well", "lit", "bright", "modern", "clean", "shot", "scene", "view",
            "angle", "wide", "side", "top",
        }
        hint_queries: list[str] = []
        for hint in scene_hints[:4]:
            hint_words = [
                w for w in re.findall(r"[a-z0-9]+", hint.lower())
                if len(w) > 2 and w not in BAD_VISUAL_TAGS and w not in query_stop_words
            ]
            if len(hint_words) >= 2:
                hint_queries.append(" ".join(hint_words[:4]))
        stock_queries = hint_queries + dev_visual_queries
        print(f"[INFO] Stock queries: {stock_queries}")

        for q in stock_queries:
            if len(photo_pool) >= photo_segments:
                break
            stock_hits = fetch_unsplash_pool(q, need_count=1, story_context=story_context, run_id=run_id)
            if not stock_hits:
                stock_hits = fetch_pixabay_pool(q, need_count=1, story_context=story_context, run_id=run_id)
            for p, _kind in stock_hits:
                temp_files.append(p)
                if _accept_photo(p, seen_hashes):
                    photo_pool.append(p)

        clean_photos = photo_pool[:photo_segments]
        if not clean_photos:
            fb_path = f"/tmp/fb_0_{run_id}.jpg"
            create_styled_bg_image(fb_path, 0)
            temp_files.append(fb_path)
            clean_photos.append(fb_path)

        print(f"[INFO] Photo pool ({len(clean_photos)}): {[os.path.basename(x) for x in clean_photos]}")

        n_photos = len(clean_photos)
        timeline: list[str] = []

        # Tráo thứ tự nhẹ theo từng lượt để tránh lặp y hệt chu kỳ 0-1-2-0-1-2
        order_base = list(range(n_photos))
        for idx_seg in range(photo_segments):
            cycle_idx = idx_seg // n_photos
            pos_in_cycle = idx_seg % n_photos
            shifted_idx = (pos_in_cycle + cycle_idx * 2) % n_photos
            cand = clean_photos[order_base[shifted_idx]]
            if timeline and cand == timeline[-1] and n_photos > 1:
                cand = clean_photos[(shifted_idx + 1) % n_photos]
            timeline.append(cand)

        # Chèn tối đa 2 card chữ key fact: khoảng giữa và gần cuối video
        for k, fact in enumerate(facts):
            fact_path = f"/tmp/fact_card_{run_id}_{k}.jpg"
            create_fact_card(fact, fact_path, bg_path=clean_photos[k % n_photos])
            temp_files.append(fact_path)
            pos = round(target_segments * (0.4 if k == 0 else 0.75))
            timeline.insert(min(pos, len(timeline)), fact_path)
        print(f"[INFO] Key fact cards: {facts}")

        seg_dur = duration / len(timeline)
        seen_count: dict[str, int] = {}

        for i, src_path in enumerate(timeline):
            seg_out = f"/tmp/seg_{run_id}_{i}.mp4"
            repeat_idx = seen_count.get(src_path, 0)
            seen_count[src_path] = repeat_idx + 1
            # Khi ảnh lặp lại, nhảy mode chênh hẳn (2 hoặc 3 bước) để đổi hẳn hướng zoom/lia
            mode_val = (i + repeat_idx * 2 + 1) % 5
            render_image_segment(
                src_path,
                seg_dur,
                seg_out,
                mode=mode_val,
                card_png=card_path,
                show_header=(i < 2),
            )
            segment_mp4s.append(seg_out)
            temp_files.append(seg_out)

        concat_list = f"/tmp/concat_list_{run_id}.txt"
        temp_files.append(concat_list)
        with open(concat_list, "w", encoding="utf-8") as f:
            for seg_file in segment_mp4s:
                f.write(f"file '{seg_file}'\n")

        merged_bg = f"/tmp/merged_bg_{run_id}.mp4"
        temp_files.append(merged_bg)
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_list, "-c", "copy", merged_bg],
            check=True,
        )

        bg_dur = get_audio_duration(merged_bg)
        effective_dur = min(duration, bg_dur) if bg_dur > 0 else duration

        if spoken_script.strip() or word_timings:
            ass_path = out_mp4.replace(".mp4", ".ass")
            create_ass_from_script(
                spoken_script,
                effective_dur,
                ass_path,
                words_per_chunk=3,
                word_timings=word_timings,
            )
            temp_files.append(ass_path)
            escaped_ass = ass_path.replace("\\", "/").replace(":", "\\:")
            sub_filter = f"ass='{escaped_ass}'"
        else:
            escaped_srt = srt_path.replace("\\", "/").replace(":", "\\:")
            sub_filter = (
                f"subtitles='{escaped_srt}':force_style="
                "'FontName=DejaVu Sans,FontSize=15,Bold=1,"
                "PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
                "BorderStyle=1,Outline=2,Shadow=1,Alignment=2,MarginV=150'"
            )

        bgm_file = pick_bgm_file("assets/bgm")
        if bgm_file:
            print(f"[INFO] Mixing BGM: {os.path.basename(bgm_file)}")

        mux_cmd = build_ffmpeg_mux_cmd(
            merged_bg=merged_bg,
            mp3_path=mp3_path,
            sub_filter=sub_filter,
            duration=effective_dur,
            out_mp4=out_mp4,
            bgm_path=bgm_file,
            bgm_volume=0.06,
        )
        subprocess.run(mux_cmd, check=True)
    finally:
        for p in temp_files:
            _safe_remove(p)


def send_telegram_video(video_path: str, caption: str = "") -> None:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        raise ValueError("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID environment variable.")

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendVideo"
    with open(video_path, "rb") as vf:
        files = {"video": (os.path.basename(video_path), vf, "video/mp4")}
        data = {
            "chat_id": TELEGRAM_CHAT_ID,
            "caption": caption[:1024],
            "supports_streaming": "true",
        }
        resp = requests.post(url, data=data, files=files, timeout=180)
        resp.raise_for_status()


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
        mp3_path = f"/tmp/story_{idx}.mp3"
        srt_path = f"/tmp/story_{idx}.srt"
        mp4_path = f"/tmp/story_{idx}.mp4"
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


if __name__ == "__main__":
    main()