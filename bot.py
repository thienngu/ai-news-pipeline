import asyncio
import datetime
from email.utils import parsedate_to_datetime
import html
import json
import math
import os
import re
import subprocess
import time
from urllib.parse import urljoin

import edge_tts
import feedparser
from PIL import Image, ImageFilter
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
    # Xóa các dòng phân cách ---, ***, ___
    text = re.sub(r"^\s*[-*_]{3,}\s*$", "", text, flags=re.MULTILINE)
    # Xóa heading kiểu ### ở đầu dòng
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.MULTILINE)
    # Xóa toàn bộ dấu * (cả ** lẫn * đơn) và backtick `
    text = re.sub(r"[*`]+", "", text)
    # Gộp nhiều dòng trống liên tiếp thành tối đa 2 dòng trống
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
    # Deduplicate by title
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


def create_srt_from_script(script_text: str, duration: float, srt_path: str, words_per_chunk: int = 5) -> None:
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
    """
    Trả về danh sách dict gồm: title, script, visual, source_url cho từng STORY.
    """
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
    # 1. Chuẩn hóa tên thương hiệu/thuật ngữ để TTS phát âm tự nhiên, không đọc "dot"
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

    # 2. Chuyển ký hiệu tiền tệ & phần trăm sang chữ nói tự nhiên
    text = re.sub(r"\$(\d+(?:\.\d+)?)\s?[Bb]\b", r"\1 billion dollars", text)
    text = re.sub(r"\$(\d+(?:\.\d+)?)\s?[Mm]\b", r"\1 million dollars", text)
    text = re.sub(r"(\d+(?:\.\d+)?)%", r"\1 percent", text)

    # 3. Chuẩn hóa dấu ngắt nhịp để giọng đọc lên xuống có hồn hơn
    text = text.replace(" - ", " — ")
    text = text.replace("...", " — ")

    # Đảm bảo sau dấu chấm/hỏi/than luôn có khoảng trắng chuẩn để TTS nghỉ nhịp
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


def fetch_article_images(article_url: str, max_images: int = 2) -> list[str]:
    """Lấy tối đa max_images ảnh đại diện/OG từ bài báo gốc."""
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
    candidates = []
    for pat in meta_patterns:
        for m in re.findall(pat, page_html, flags=re.IGNORECASE):
            clean_url = html.unescape(m).strip()
            abs_url = urljoin(article_url, clean_url)
            if abs_url.startswith("http") and abs_url not in candidates:
                candidates.append(abs_url)

    saved_paths = []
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
                if w < 400 or h < 200:
                    continue
                im.save(final_path, "JPEG", quality=90)
                saved_paths.append(final_path)
        except Exception as exc:
            print(f"[WARN] Download article image failed ({img_url}): {exc}")
        finally:
            if os.path.exists(raw_path):
                os.remove(raw_path)

    return saved_paths


def fetch_pixabay_media(query: str, need_video: bool = False) -> tuple[str | None, str]:
    """Lấy 1 clip hoặc 1 ảnh công nghệ sạch từ Pixabay API."""
    if not PIXABAY_API_KEY:
        return None, "image"

    tech_keywords = [
        w.lower()
        for w in re.findall(r"[A-Za-z]{3,}", query)
        if w.lower() not in {"b-roll", "screenshot", "image", "photo", "video", "showing", "with", "from", "that", "this"}
    ]
    q = " ".join(tech_keywords[:2]) if tech_keywords else "smartphone technology"

    try:
        if need_video:
            resp = requests.get(
                "https://pixabay.com/api/videos/",
                params={"key": PIXABAY_API_KEY, "q": q, "per_page": 6, "safesearch": "true"},
                timeout=15,
            )
            resp.raise_for_status()
            hits = resp.json().get("hits") or []
            for hit in hits:
                tags = (hit.get("tags") or "").lower()
                # Loại các clip dễ ra cảnh sân khấu/nhạc hội/đám đông
                if any(bad in tags for bad in ("concert", "stage", "singer", "music", "party", "wedding")):
                    continue
                vids = hit.get("videos") or {}
                for size_key in ("medium", "large", "small"):
                    info = vids.get(size_key) or {}
                    url = info.get("url")
                    if url:
                        dl = requests.get(url, timeout=40)
                        dl.raise_for_status()
                        out_mp4 = "/tmp/pixabay_clip.mp4"
                        with open(out_mp4, "wb") as f:
                            f.write(dl.content)
                        return out_mp4, "video"

        resp = requests.get(
            "https://pixabay.com/api/",
            params={"key": PIXABAY_API_KEY, "q": q, "image_type": "photo", "per_page": 6, "safesearch": "true"},
            timeout=15,
        )
        resp.raise_for_status()
        hits = resp.json().get("hits") or []
        for hit in hits:
            tags = (hit.get("tags") or "").lower()
            if any(bad in tags for bad in ("concert", "stage", "singer", "music", "party", "wedding")):
                continue
            img_url = hit.get("largeImageURL") or hit.get("webformatURL")
            if img_url:
                dl = requests.get(img_url, timeout=20)
                dl.raise_for_status()
                raw_img = "/tmp/pixabay_raw.jpg"
                out_jpg = "/tmp/pixabay_img.jpg"
                with open(raw_img, "wb") as f:
                    f.write(dl.content)
                with Image.open(raw_img) as im:
                    im = im.convert("RGB")
                    im.save(out_jpg, "JPEG", quality=90)
                if os.path.exists(raw_img):
                    os.remove(raw_img)
                return out_jpg, "image"
    except Exception as exc:
        print(f"[WARN] Pixabay API error: {exc}")

    return None, "image"


def render_image_segment(img_path: str, seg_duration: float, out_seg_mp4: str, zoom_in: bool = True) -> None:
    """Biến 1 ảnh thành đoạn video 1080x1920 có nền mờ (blurred backdrop) + zoom nhẹ."""
    fps = 25
    total_frames = max(int(math.ceil(seg_duration * fps)), 25)
    zoom_expr = f"1+0.08*(on/{total_frames})" if zoom_in else f"1.08-0.08*(on/{total_frames})"

    filter_complex = (
        f"[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
        f"boxblur=24:6,eq=brightness=-0.22[bg];"
        f"[0:v]scale=1040:1200:force_original_aspect_ratio=decrease,"
        f"zoompan=z='{zoom_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={total_frames}:s=1040x1040:fps={fps},"
        f"eq=brightness=-0.05[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2-60:shortest=1,format=yuv420p[v]"
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-loop",
        "1",
        "-i",
        img_path,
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

def render_video_segment(clip_path: str, seg_duration: float, out_seg_mp4: str) -> None:
    """Chuẩn hóa clip video về khung dọc 1080x1920 đúng độ dài phân cảnh."""
    vf = (
        "scale=1080:1920:force_original_aspect_ratio=increase,"
        "crop=1080:1920,eq=brightness=-0.15,fps=25,format=yuv420p"
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-stream_loop",
        "-1",
        "-i",
        clip_path,
        "-t",
        f"{seg_duration:.2f}",
        "-vf",
        vf,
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


def create_styled_bg_image(out_jpg: str, accent_variant: int = 0) -> None:
    """Tạo ảnh nền tối 1080x1920 dự phòng khi thiếu ảnh/key."""
    base_colors = [(14, 19, 32), (20, 17, 34), (12, 24, 30)]
    bg = base_colors[accent_variant % len(base_colors)]
    img = Image.new("RGB", (1080, 1920), color=bg)
    img = img.filter(ImageFilter.GaussianBlur(radius=2))
    img.save(out_jpg, "JPEG", quality=90)


def build_short_video_hybrid(
    mp3_path: str,
    srt_path: str,
    out_mp4: str,
    article_url: str = "",
    visual_hint: str = "artificial intelligence technology",
) -> None:
    """Phương án B: Ưu tiên ảnh bài báo gốc -> bù bằng Pixabay API -> ghép 4 phân cảnh + SRT + MP3."""
    duration = get_audio_duration(mp3_path)
    num_segments = 4
    seg_dur = duration / num_segments

    temp_files: list[str] = []
    segment_mp4s: list[str] = []

    try:
        article_imgs = fetch_article_images(article_url, max_images=2)
        temp_files.extend(article_imgs)

        sources: list[tuple[str, str]] = []
        for idx in range(num_segments):
            if idx < len(article_imgs):
                sources.append((article_imgs[idx], "image"))
            elif idx == 2:
                pb_path, pb_kind = fetch_pixabay_media(visual_hint, need_video=True)
                if pb_path:
                    temp_files.append(pb_path)
                    sources.append((pb_path, pb_kind))
                elif article_imgs:
                    sources.append((article_imgs[0], "image"))
                else:
                    fb_path = f"/tmp/fb_{idx}.jpg"
                    create_styled_bg_image(fb_path, accent_variant=idx)
                    temp_files.append(fb_path)
                    sources.append((fb_path, "image"))
            else:
                pb_path, pb_kind = fetch_pixabay_media(visual_hint, need_video=False)
                if pb_path:
                    temp_files.append(pb_path)
                    sources.append((pb_path, pb_kind))
                elif article_imgs:
                    sources.append((article_imgs[-1], "image"))
                else:
                    fb_path = f"/tmp/fb_{idx}.jpg"
                    create_styled_bg_image(fb_path, accent_variant=idx)
                    temp_files.append(fb_path)
                    sources.append((fb_path, "image"))

        for i, (src_path, kind) in enumerate(sources):
            seg_out = f"/tmp/seg_{i}.mp4"
            if kind == "video":
                render_video_segment(src_path, seg_dur, seg_out)
            else:
                render_image_segment(src_path, seg_dur, seg_out, zoom_in=(i % 2 == 0))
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
            [
                "ffmpeg",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                concat_list,
                "-c",
                "copy",
                merged_bg,
            ],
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
                    "PrimaryColour=&H0000FFFF,OutlineColour=&H80000000,"
                    "BorderStyle=3,Outline=1,Shadow=0,Alignment=2,MarginV=95'"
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


def send_telegram_audio(mp3_path: str, title: str, story_num: int) -> None:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        raise ValueError("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID environment variable.")

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendAudio"
    with open(mp3_path, "rb") as f:
        files = {"audio": (os.path.basename(mp3_path), f, "audio/mpeg")}
        data = {
            "chat_id": TELEGRAM_CHAT_ID,
            "title": title[:64],
            "performer": "AI News TTS",
            "caption": f"Story {story_num} Voiceover ({TTS_VOICE})",
        }
        resp = requests.post(url, data=data, files=files, timeout=60)
        resp.raise_for_status()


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
        title = story["title"]
        spoken_script = story["script"]
        visual_hint = story["visual"]
        source_url = story["source_url"]

        mp3_file = f"/tmp/story_{idx}.mp3"
        srt_file = f"/tmp/story_{idx}.srt"
        mp4_file = f"/tmp/story_{idx}.mp4"
        try:
            generate_mp3(spoken_script, mp3_file, voice=TTS_VOICE)
            send_telegram_audio(mp3_file, title=title, story_num=idx)
            time.sleep(0.5)

            if RENDER_ALL_STORIES or idx == 1:
                duration = get_audio_duration(mp3_file)
                create_srt_from_script(spoken_script, duration, srt_file, words_per_chunk=3)
                build_short_video_hybrid(
                    mp3_path=mp3_file,
                    srt_path=srt_file,
                    out_mp4=mp4_file,
                    article_url=source_url,
                    visual_hint=visual_hint,
                )
                send_telegram_video(mp4_file, title=title, story_num=idx)
                time.sleep(0.5)
        except Exception as exc:
            print(f"[WARN] Failed TTS/video/send for Story {idx}: {exc}")
        finally:
            for fpath in (mp3_file, srt_file, mp4_file):
                if os.path.exists(fpath):
                    try:
                        os.remove(fpath)
                    except OSError:
                        pass

    print("Successfully generated scripts, TTS audio, video, and sent to Telegram.")


if __name__ == "__main__":
    main()