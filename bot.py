import asyncio
import datetime
from email.utils import parsedate_to_datetime
import html
import json
import math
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


def generate_scripts_with_gemini(articles: list[dict]) -> str:
    if not GEMINI_API_KEY:
        raise ValueError("Missing GEMINI_API_KEY environment variable.")

    articles_payload = json.dumps(articles, ensure_ascii=False, indent=2)

    prompt = f"""
You are a top-performing US/EU tech YouTuber and short-form video creator (think MKBHD meets Fireship—sharp, conversational, insightful, zero fluff).
From the list of articles below, pick the TOP 3 most impactful or intriguing AI stories for a US/EU audience.

STYLE & CULTURAL RULES FOR VOICEOVER:
- Write for the EAR, not the eye: use short, punchy sentences, natural contractions (it's, don't, here's, you're), and active voice.
- HOOK (First sentence): Start immediately with a surprising number, high-stakes conflict, or direct impact on the viewer. NEVER start with "If you've ever...", "In today's fast-paced world...", or "Listen up!".
- BODY: Explain why this actually matters (money, privacy, jobs, regulation, or real-world tech shift) using concrete details instead of vague hype.
- ENDING (Last sentence): End with a sharp takeaway or a debate-sparking question for comments. NEVER use AI clichés like "It's a stark reminder...", "Only time will tell...", or "This isn't just about X, it's about Y."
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

VISUAL: <1 short line suggesting B-roll or screenshot>
SOURCE: <Source URL>

(Leave one blank line between stories, then output STORY 2 and STORY 3 in the exact same structure.)

Articles:
{articles_payload}
""".strip()

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.6,
            "maxOutputTokens": 4096,
        },
    }

    resp = requests.post(
        f"{GEMINI_ENDPOINT}?key={GEMINI_API_KEY}",
        json=payload,
        timeout=60,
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


def create_srt_from_script(script_text: str, duration: float, srt_path: str, words_per_chunk: int = 3) -> None:
    words = script_text.strip().split()
    if not words:
        return
    chunks = [" ".join(words[i : i + words_per_chunk]) for i in range(0, len(words), words_per_chunk)]
    total_words = len(words)
    elapsed = 0.0
    lines = []

    for idx, chunk in enumerate(chunks, start=1):
        chunk_words = len(chunk.split())
        seg_dur = duration * (chunk_words / total_words)
        start_t = elapsed
        end_t = duration if idx == len(chunks) else elapsed + seg_dur
        elapsed = end_t

        lines.append(str(idx))
        lines.append(f"{format_srt_time(start_t)} --> {format_srt_time(end_t)}")
        lines.append(chunk)
        lines.append("")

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


def fetch_article_images(article_url: str, max_images: int = 3) -> list[str]:
    """Lấy ảnh OG/Twitter trước, sau đó cào thêm ảnh thật trong nội dung bài báo."""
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
            if abs_url.startswith("http") and abs_url not in candidates:
                candidates.append(abs_url)

    # Cào thêm các thẻ <img> trong trang nếu chưa đủ ứng viên
    img_tags = re.findall(r"<img\b[^>]*>", page_html, flags=re.IGNORECASE)
    skip_tokens = ("avatar", "icon", "logo", "sprite", "emoji", "badge", "pixel", "tracking", "author")
    for tag in img_tags:
        src_m = re.search(r'(?:data-src|data-lazy-src|src)=["\']([^"\']+)["\']', tag, flags=re.IGNORECASE)
        if not src_m:
            continue
        raw_src = html.unescape(src_m.group(1)).strip()
        if not raw_src or raw_src.startswith("data:"):
            continue
        abs_url = urljoin(article_url, raw_src)
        low = abs_url.lower()
        if any(tok in low for tok in skip_tokens) or low.endswith(".svg"):
            continue
        if abs_url.startswith("http") and abs_url not in candidates:
            candidates.append(abs_url)
        if len(candidates) >= max_images * 4:
            break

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
                if w < 520 or h < 280:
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
    clean_title = re.sub(r"\s+", " ", title_text).strip()
    if len(clean_title) > 58:
        clean_title = clean_title[:55].rstrip() + "..."

    words = clean_title.split()
    lines: list[str] = []
    cur = ""
    for w in words:
        test = f"{cur} {w}".strip()
        bbox = draw.textbbox((0, 0), test, font=font)
        if bbox[2] - bbox[0] <= width - 56:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = w
            if len(lines) == 2:
                break
    if cur and len(lines) < 2:
        lines.append(cur)

    line_height = 46
    total_text_h = len(lines) * line_height
    y_start = (height - total_text_h) // 2 - 2

    for idx_line, line in enumerate(lines):
        draw.text((34, y_start + idx_line * line_height), line, font=font, fill=(248, 250, 252, 255))

    card.save(out_png, "PNG")


def create_segment_badge(label: str, out_png: str) -> None:
    """Tạo nhãn nhỏ góc trên phải khung ảnh để tạo nhịp chuyển cảnh rõ ràng."""
    width, height = 260, 48
    badge = Image.new("RGBA", (width, height), (2, 6, 23, 210))
    draw = ImageDraw.Draw(badge)
    draw.rounded_rectangle([0, 0, width - 1, height - 1], radius=10, outline=(56, 189, 248, 200), width=2)

    font = _load_font(22, bold=True)
    txt = label.upper()[:22]
    bbox = draw.textbbox((0, 0), txt, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    draw.text(((width - tw) // 2, (height - th) // 2 - 2), txt, font=font, fill=(125, 211, 252, 255))
    badge.save(out_png, "PNG")


def fetch_pixabay_pool(query: str, need_count: int = 3) -> list[tuple[str, str]]:
    """Lấy ảnh công nghệ hiện đại, trung tính; chặn cứng đồ ăn, đời sống, cyborg và thiết bị đời cũ."""
    if not PIXABAY_API_KEY or need_count <= 0:
        return []

    bad_tags = {
        "food", "sushi", "roll", "rolls", "meal", "restaurant", "dining",
        "drink", "coffee", "tea", "table", "dish", "plate", "eat", "eating",
        "fruit", "vegetable", "cake", "pizza", "burger", "noodle", "salad",
        "concert", "stage", "singer", "music", "party", "wedding",
        "robot", "cyborg", "alien", "fantasy", "cartoon", "anime", "cosplay",
        "coral", "ocean", "underwater", "beach", "bed", "bedroom", "dress",
        "vintage", "retro", "old", "outdated", "note", "galaxy",
        "girl", "woman", "man", "model", "portrait", "selfie",
    }

    tech_keywords = [
        w.lower()
        for w in re.findall(r"[A-Za-z]{3,}", query)
        if w.lower() not in {
            "b-roll", "screenshot", "image", "photo", "video", "showing",
            "with", "from", "that", "this", "artificial", "intelligence",
            "user", "users", "thing", "things", "news", "update", "phone", "phones",
        }
    ]
    base_q = " ".join(tech_keywords[:2]) if tech_keywords else "digital interface"
    search_queries = [base_q, "software code", "modern workspace", "data screen"]

    results: list[tuple[str, str]] = []
    seen_ids = set()

    for q in search_queries:
        if len(results) >= need_count:
            break
        try:
            resp = requests.get(
                "https://pixabay.com/api/",
                params={"key": PIXABAY_API_KEY, "q": q, "image_type": "photo", "per_page": 18, "safesearch": "true"},
                timeout=15,
            )
            resp.raise_for_status()
            hits = resp.json().get("hits") or []
            random.shuffle(hits)
            for hit in hits:
                img_id = hit.get("id")
                tags = (hit.get("tags") or "").lower()
                tag_tokens = set(re.findall(r"[a-z]+", tags))
                if img_id in seen_ids or (tag_tokens & bad_tags):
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
                        if w < 600 or h < 350:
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
    badge_png: str | None = None,
) -> None:
    """Đa dạng hóa khung ảnh + hướng pan/crop để video có nhịp chuyển động rõ rệt."""
    fps = 25
    d = max(seg_duration, 1.5)

    # Xoay vòng 5 layout/chuyển động khác nhau giữa các phân cảnh
    preset_id = mode % 5
    if preset_id == 0:
        # Khung rộng tiêu chuẩn, pan trái -> phải
        fg_w, fg_h, pos_x, pos_y = 1000, 920, 40, 345
        fg_chain = (
            "scale=1220:1120:force_original_aspect_ratio=increase,setsar=1,"
            f"crop=w={fg_w}:h={fg_h}:x='(iw-{fg_w})*(t/{d:.2f})':y='(ih-{fg_h})/2',eq=brightness=-0.03[fg]"
        )
    elif preset_id == 1:
        # Khung hơi cao hơn, pan trên -> dưới
        fg_w, fg_h, pos_x, pos_y = 1000, 980, 40, 320
        fg_chain = (
            "scale=1120:1240:force_original_aspect_ratio=increase,setsar=1,"
            f"crop=w={fg_w}:h={fg_h}:x='(iw-{fg_w})/2':y='(ih-{fg_h})*(t/{d:.2f})',eq=brightness=-0.03[fg]"
        )
    elif preset_id == 2:
        # Cận cảnh (zoom/crop sâu hơn vào một vùng), pan phải -> trái
        fg_w, fg_h, pos_x, pos_y = 1000, 880, 40, 365
        fg_chain = (
            "scale=1420:1250:force_original_aspect_ratio=increase,setsar=1,"
            f"crop=w={fg_w}:h={fg_h}:x='(iw-{fg_w})*(1-(t/{d:.2f}))':y='(ih-{fg_h})*0.35',eq=brightness=-0.02[fg]"
        )
    elif preset_id == 3:
        # Khung gọn hơn, canh hơi lệch trái, pan dưới -> trên
        fg_w, fg_h, pos_x, pos_y = 940, 860, 40, 370
        fg_chain = (
            "scale=1160:1160:force_original_aspect_ratio=increase,setsar=1,"
            f"crop=w={fg_w}:h={fg_h}:x='(iw-{fg_w})/2':y='(ih-{fg_h})*(1-(t/{d:.2f}))',eq=brightness=-0.03[fg]"
        )
    else:
        # Khung hơi lệch phải, pan trái -> phải chậm
        fg_w, fg_h, pos_x, pos_y = 940, 880, 100, 355
        fg_chain = (
            "scale=1200:1120:force_original_aspect_ratio=increase,setsar=1,"
            f"crop=w={fg_w}:h={fg_h}:x='(iw-{fg_w})*(t/{d:.2f})':y='(ih-{fg_h})*0.6',eq=brightness=-0.03[fg]"
        )

    bg_chain = (
        "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
        "boxblur=28:8,eq=brightness=-0.42[bg];"
    )

    inputs = ["-loop", "1", "-i", img_path]
    complex_parts = [bg_chain, f"[0:v]{fg_chain};"]
    cur_label = "[bg]"
    inp_idx = 1

    if card_png and os.path.exists(card_png):
        inputs.extend(["-loop", "1", "-i", card_png])
        complex_parts.append(f"[{inp_idx}:v]scale=1000:145,setsar=1[card];")
        complex_parts.append(f"{cur_label}[card]overlay=40:155:shortest=1[after_card];")
        cur_label = "[after_card]"
        inp_idx += 1

    complex_parts.append(f"{cur_label}[fg]overlay={pos_x}:{pos_y}:shortest=1[after_fg];")
    cur_label = "[after_fg]"

    if badge_png and os.path.exists(badge_png):
        inputs.extend(["-loop", "1", "-i", badge_png])
        bx = max(40, pos_x + fg_w - 280)
        by = max(160, pos_y + 20)
        complex_parts.append(f"[{inp_idx}:v]setsar=1[badge];")
        complex_parts.append(f"{cur_label}[badge]overlay={bx}:{by}:shortest=1[after_badge];")
        cur_label = "[after_badge]"
        inp_idx += 1

    complex_parts.append(f"{cur_label}fps={fps},format=yuv420p[v]")
    filter_complex = "".join(complex_parts)

    cmd = [
        "ffmpeg",
        "-y",
        *inputs,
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


def render_video_segment(
    clip_path: str,
    seg_duration: float,
    out_seg_mp4: str,
    card_png: str | None = None,
) -> None:
    """Chuẩn hóa clip video về khung nội dung thống nhất 1080x1920 + card tiêu đề."""
    bg_chain = (
        "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
        "boxblur=28:8,eq=brightness=-0.42[bg];"
    )
    fg_chain = (
        "[0:v]scale=1000:920:force_original_aspect_ratio=increase,crop=1000:920,"
        "setsar=1,eq=brightness=-0.05,fps=25[fg];"
    )
    if card_png and os.path.exists(card_png):
        filter_complex = (
            f"{bg_chain}{fg_chain}"
            f"[1:v]scale=1000:145,setsar=1[card];"
            f"[bg][card]overlay=40:155:shortest=1[tmp];"
            f"[tmp][fg]overlay=40:345:shortest=1,format=yuv420p[v]"
        )
        cmd = [
            "ffmpeg",
            "-y",
            "-stream_loop",
            "-1",
            "-i",
            clip_path,
            "-loop",
            "1",
            "-i",
            card_png,
            "-t",
            f"{seg_duration:.2f}",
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
        filter_complex = f"{bg_chain}{fg_chain}[bg][fg]overlay=40:345:shortest=1,format=yuv420p[v]"
        cmd = [
            "ffmpeg",
            "-y",
            "-stream_loop",
            "-1",
            "-i",
            clip_path,
            "-t",
            f"{seg_duration:.2f}",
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
    visual_hint: str = "digital interface",
    story_title: str = "AI Tech Update",
) -> None:
    """Dựng video dọc 1080x1920 với nhịp đổi cảnh ~4-5s/cảnh, tránh lặp 2 cảnh kề nhau."""
    duration = get_audio_duration(mp3_path)
    temp_files: list[str] = []
    segment_mp4s: list[str] = []

    try:
        card_path = "/tmp/headline_card.png"
        create_headline_card(story_title, card_path)
        temp_files.append(card_path)

        pool: list[tuple[str, str]] = []
        article_imgs = fetch_article_images(article_url, max_images=3)
        for p in article_imgs:
            temp_files.append(p)
            pool.append((p, "image"))

        pb_items = fetch_pixabay_pool(visual_hint, need_count=3)
        for p, kind in pb_items:
            temp_files.append(p)
            pool.append((p, kind))

        if not pool:
            fb_path = "/tmp/fb_0.jpg"
            create_styled_bg_image(fb_path, 0)
            temp_files.append(fb_path)
            pool.append((fb_path, "image"))

        # Nhịp ~4.2s mỗi phân cảnh (tối thiểu 5 cảnh, tối đa 8 cảnh)
        num_segments = max(5, min(8, int(round(duration / 4.2))))
        seg_dur = duration / num_segments

        # Chọn chuỗi phân cảnh tránh lặp trực tiếp 2 cảnh liền kề nếu có >= 2 nguồn
        sources: list[tuple[str, str]] = []
        last_path = None
        for idx in range(num_segments):
            candidates = [item for item in pool if item[0] != last_path] or pool
            chosen = candidates[idx % len(candidates)]
            sources.append(chosen)
            last_path = chosen[0]

        badge_labels = ["THE HOOK", "CONTEXT", "KEY DETAIL", "WHY IT MATTERS", "REAL IMPACT", "THE SHIFT", "BOTTOM LINE", "TAKEAWAY"]

        for i, (src_path, kind) in enumerate(sources):
            seg_out = f"/tmp/seg_{i}.mp4"
            badge_out = f"/tmp/badge_{i}.png"
            create_segment_badge(badge_labels[i % len(badge_labels)], badge_out)
            temp_files.append(badge_out)

            if kind == "video":
                render_video_segment(src_path, seg_dur, seg_out, card_png=card_path)
            else:
                render_image_segment(src_path, seg_dur, seg_out, mode=i, card_png=card_path, badge_png=badge_out)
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

        escaped_srt = srt_path.replace("\\", "/").replace(":", "\\:")
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-i",
                merged_bg,
                "-i",
                mp3_path,
                "-t",
                f"{duration:.2f}",
                "-vf",
                (
                    f"subtitles='{escaped_srt}':force_style="
                    "'FontName=DejaVu Sans,FontSize=15,Bold=1,"
                    "PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
                    "BorderStyle=1,Outline=2,Shadow=1,Alignment=2,MarginV=85'"
                ),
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
            ],
            check=True,
        )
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