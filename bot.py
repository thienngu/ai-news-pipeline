import datetime
import json
import os
import re
import time
from email.utils import parsedate_to_datetime
import feedparser
import requests

import asyncio
import edge_tts

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()

TTS_VOICE = os.environ.get("TTS_VOICE", "en-US-GuyNeural").strip()
TTS_RATE = os.environ.get("TTS_RATE", "+5%").strip()
TTS_PITCH = os.environ.get("TTS_PITCH", "+0Hz").strip()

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

def extract_scripts_by_story(formatted_text: str) -> list[tuple[str, str]]:
    """
    Trả về danh sách các tuple: (title, script_text) cho từng STORY.
    """
    results = []
    # Tách theo các khối bắt đầu bằng STORY <số>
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
        if script_match:
            script_body = script_match.group(1).strip()
            # Gom xuống dòng thành 1 đoạn mượt để TTS đọc liền mạch
            script_body = re.sub(r"\n+", " ", script_body)
            script_body = re.sub(r"\s{2,}", " ", script_body).strip()
            if script_body:
                results.append((title, script_body))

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


def main() -> None:
    articles = fetch_articles(hours=24, max_items=12)
    if not articles:
        send_telegram_message("AI News Bot: No articles found from RSS feeds today.")
        return

    header = f"AI Tech News & Scripts ({datetime.date.today().isoformat()})\n" + "=" * 32 + "\n\n"
    scripts = generate_scripts_with_gemini(articles)
    send_telegram_message(header + scripts)

    parsed_stories = extract_scripts_by_story(scripts)
    for idx, (title, spoken_script) in enumerate(parsed_stories, start=1):
        mp3_file = f"/tmp/story_{idx}.mp3"
        try:
            generate_mp3(spoken_script, mp3_file, voice=TTS_VOICE)
            send_telegram_audio(mp3_file, title=title, story_num=idx)
            time.sleep(0.5)
        except Exception as exc:
            print(f"[WARN] Failed TTS/send for Story {idx}: {exc}")
        finally:
            if os.path.exists(mp3_file):
                os.remove(mp3_file)

    print("Successfully generated scripts, TTS audio, and sent to Telegram.")


if __name__ == "__main__":
    main()