"""Golden test: chạy cả pipeline với dữ liệu giả cố định (không gọi mạng, không chạy ffmpeg thật),
ghi lại mọi việc bot định làm rồi so với lần chụp trước.

Cách dùng (chạy trên cùng một máy):
  1. Trước khi sửa code:  python tests/golden/run_golden.py --update   (chụp ảnh chuẩn từ code hiện tại)
  2. Sửa code
  3. Sau khi sửa:         python tests/golden/run_golden.py            (GIỐNG HỆT = hành vi không đổi)

Ảnh chuẩn (expected.json) phụ thuộc môi trường (font, phiên bản Pillow) nên không commit.
"""
import contextlib
import hashlib
import io
import json
import os
import random
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
import types
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
EXPECTED = os.path.join(HERE, "expected.json")
ACTUAL = os.path.join(HERE, "actual.json")
TMP = tempfile.mkdtemp(prefix="golden_").replace("\\", "/")

os.chdir(ROOT)
sys.path.insert(0, ROOT)
os.environ.update({
    "GEMINI_API_KEY": "GKEY", "TELEGRAM_BOT_TOKEN": "TTOKEN", "TELEGRAM_CHAT_ID": "CHAT",
    "UNSPLASH_ACCESS_KEY": "UKEY", "PIXABAY_API_KEY": "PKEY", "RENDER_ALL_STORIES": "true",
    "TMP_DIR": TMP,
})
for k in ("TTS_VOICE", "TTS_RATE", "TTS_PITCH"):
    os.environ.pop(k, None)

import edge_tts  # noqa: E402
import feedparser  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402
import requests  # noqa: E402

records: list = []


def norm(x):
    if isinstance(x, str):
        # Thư mục tạm đổi tên mỗi lần chạy; filter phụ đề của ffmpeg dùng dạng đã escape "C\:/..."
        for path, tag in ((TMP, "<TMP>"), (ROOT.replace("\\", "/"), "<ROOT>")):
            x = x.replace(path.replace(":", "\\:"), tag).replace(path, tag)
        return x
    if isinstance(x, (list, tuple)):
        return [norm(i) for i in x]
    if isinstance(x, dict):
        return {k: norm(v) for k, v in x.items()}
    return x


def md5(path):
    with open(path, "rb") as f:
        return hashlib.md5(f.read()).hexdigest()


# ---------- id / thời gian cố định ----------
os.getpid = lambda: 4242
_uuid_n = [0]


def fake_uuid4():
    _uuid_n[0] += 1
    return uuid.UUID(hex=f"{_uuid_n[0]:08x}" + "0" * 24)


uuid.uuid4 = fake_uuid4
random.seed(0)
time.sleep = lambda s: None

# ---------- RSS giả: feed đầu tiên trả 3 bài, các feed khác rỗng (chạy được với mọi chủ đề) ----------
FAKE_ENTRIES = [
    ("Open models had their biggest year", "https://huggingface.co/blog/fake-post"),
    ("OpenAI ships a new model", "https://techcrunch.com/2026/11/30/openai-new-model/"),
    ("Siri gets an AI brain", "https://www.theverge.com/ai/123/siri"),
]
_feed_calls = [0]


def fake_parse(url):
    _feed_calls[0] += 1
    entries = [
        {"title": t, "link": link, "summary": f"<p>{t} summary</p>", "published": "Mon, 01 Jun 2026 10:00:00 GMT"}
        for t, link in (FAKE_ENTRIES if _feed_calls[0] == 1 else [])
    ]
    return types.SimpleNamespace(entries=entries)


feedparser.parse = fake_parse

# ---------- HTTP giả ----------
GEMINI_TEXT = """STORY 1
TITLE: Open Models Had Their Biggest Year

SCRIPT:
Open models just had their biggest year on Hugging Face. Downloads of small models doubled to 20% of traffic.
OpenAI and Anthropic still lead, but GPUs are cheaper and APIs costs fell $5B this year.

VISUAL_1: Close-up of hands typing on mechanical keyboard in bright studio
VISUAL_2: Well-lit developer desk with dual monitors showing code
VISUAL_3: Modern software engineering office team discussing screen
VISUAL_4: Laptop on clean wooden desk showing code diff
KEY_FACT_1: Open model downloads doubled in 2026
KEY_FACT_2: New frontier open model almost every week
SOURCE: https://huggingface.co/blog/fake-post

STORY 2
TITLE: **OpenAI Ships A New Model**

SCRIPT:
OpenAI just shipped a new model and devs are already testing it. Pin your version before switching.
KEY_FACT_1: 79% fewer refusals on code review
VISUAL_1: Server rack data center with blue lights
VISUAL_2: Developer reading terminal logs
SOURCE: https://techcrunch.com/2026/11/30/openai-new-model/

STORY 3
TITLE: Siri Gets An AI Brain

SCRIPT:
Apple is rebuilding Siri around an LLM. Expect slower rollouts in the EU.

VISUAL_1: iPhone on desk
SOURCE: https://www.theverge.com/ai/123/siri
"""

HF_PAGE = """<html><head>
<meta property="og:image" content="https://cdn-uploads.huggingface.co/production/uploads/og/hero.png">
<meta name="twitter:image" content="https://cdn-uploads.huggingface.co/production/uploads/og/hero.png">
</head><body>
<div class="blog-content">
<figure><img src="https://cdn-uploads.huggingface.co/production/uploads/a/chart_wide.png" alt="chart"><figcaption>Downloads</figcaption></figure>
<figure><img src="https://cdn-uploads.huggingface.co/production/uploads/a/photo_getty.jpg" alt="CEO"><figcaption>Image Credits: Getty Images</figcaption></figure>
<p><a href="https://cdn-uploads.huggingface.co/production/uploads/a/portrait.jpg"><img srcset="https://cdn-uploads.huggingface.co/production/uploads/a/portrait_small.jpg 400w, https://cdn-uploads.huggingface.co/production/uploads/a/portrait.jpg 1600w"></a></p>
<p><img src="https://cdn-avatars.huggingface.co/v1/production/uploads/u/avatar.png"></p>
<aside><img src="https://cdn-uploads.huggingface.co/production/uploads/a/aside.jpg"></aside>
<p><a href="/blog/other-post"><img src="https://cdn-uploads.huggingface.co/production/uploads/a/related.jpg"></a></p>
<p><img src="https://cdn-uploads.huggingface.co/production/uploads/a/small_icon_pic.jpg"></p>
<p><img src="https://cdn-uploads.huggingface.co/production/uploads/a/white_blank.jpg"></p>
<p><img src="https://169.254.169.254/latest/meta-data/internal.jpg"></p>
</div></body></html>"""


def image_bytes(url):
    h = int(hashlib.md5(url.encode()).hexdigest(), 16)
    if "white_blank" in url:
        size, base = (1800, 1200), (250, 250, 250)
    elif "small_icon" in url:
        size, base = (300, 200), (90, 90, 90)
    elif "images.unsplash.com" in url or "portrait" in url:
        size, base = (1600, 2400), (h % 200, (h >> 8) % 200, (h >> 16) % 200)
    elif "chart_wide" in url:
        size, base = (2400, 1350), (240, 240, 245)
    else:
        size, base = (1200, 675), (h % 200, (h >> 8) % 200, (h >> 16) % 200)
    im = Image.new("RGB", size, base)
    d = ImageDraw.Draw(im)
    if "white_blank" not in url:
        step = 40 + h % 60
        for x in range(0, size[0], step * 2):
            d.rectangle([x, 0, x + step, size[1]], fill=((base[0] + 120) % 256, (base[1] + 60) % 256, 200))
        rnd = random.Random(h)
        for _ in range(8):
            x0, y0 = rnd.randrange(size[0]), rnd.randrange(size[1])
            d.rectangle([x0, y0, x0 + rnd.randrange(100, 700), y0 + rnd.randrange(100, 900)], fill=(rnd.randrange(256),) * 3)
    b = io.BytesIO()
    im.save(b, "PNG" if url.split("?")[0].endswith(".png") else "JPEG", quality=90)
    return b.getvalue()


class FakeResp:
    def __init__(self, status=200, json_data=None, text="", content=b""):
        self.status_code, self._json, self.text, self.content = status, json_data, text, content

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}", response=self)

    def iter_content(self, chunk_size=1):
        for i in range(0, len(self.content), chunk_size):
            yield self.content[i:i + chunk_size]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def fake_get(url, params=None, headers=None, timeout=None, **kw):
    p = {k: v for k, v in (params or {}).items() if k != "key"}
    records.append(["GET", url, p, (headers or {}).get("Authorization", "")])
    if url == "https://huggingface.co/blog/fake-post":
        return FakeResp(text=HF_PAGE)
    if url.startswith("https://api.unsplash.com/search/photos"):
        q = params["query"]
        qh = hashlib.md5(q.encode()).hexdigest()[:10]
        results = [{
            "id": f"{qh}-{i}",
            "description": None,
            "alt_description": "plate of food on table" if i == 0 and len(q) % 2 == 0 else f"{q} photo {i}",
            "tags": [{"title": "workspace"}],
            "urls": {"raw": f"https://images.unsplash.com/photo-{qh}-{i}?ixid=abc", "regular": "x", "full": "y"},
        } for i in range(3)]
        return FakeResp(json_data={"results": results})
    if url.startswith("https://pixabay.com/api/"):
        return FakeResp(json_data={"hits": []})
    if url.startswith("https://images.unsplash.com/") or url.startswith("https://cdn-uploads.huggingface.co/"):
        return FakeResp(content=image_bytes(url))
    return FakeResp(status=404)


def fake_post(url, json=None, data=None, files=None, timeout=None, **kw):
    if "generativelanguage" in url:
        records.append(["POST-llm", url, json])
        return FakeResp(json_data={"candidates": [{"content": {"parts": [{"text": GEMINI_TEXT}]}}]})
    if url.endswith("/sendMessage"):
        records.append(["POST-tg-message", url, json])
        return FakeResp(json_data={"ok": True})
    if url.endswith("/sendVideo"):
        name, _fh, ctype = files["video"]
        records.append(["POST-tg-video", url, data, os.path.basename(name), ctype])
        return FakeResp(json_data={"ok": True})
    records.append(["POST-other", url])
    return FakeResp(status=404)


requests.get = fake_get
requests.post = fake_post


# ---------- TTS giả: giống edge-tts >= 7, chỉ trả mốc từng từ (không dấu câu) khi boundary="WordBoundary" ----------
class FakeCommunicate:
    def __init__(self, text, voice, rate, pitch, boundary="SentenceBoundary"):
        records.append(["TTS", text, voice, rate, pitch, boundary])
        self.text, self.boundary = text, boundary
        self.words = text.split()

    async def stream(self):
        yield {"type": "audio", "data": b"ID3FAKEAUDIO"}
        if self.boundary != "WordBoundary":
            yield {"type": "SentenceBoundary", "offset": 0, "duration": int(len(self.words) * 0.35 * 1e7), "text": self.text}
            return
        for i, w in enumerate(self.words):
            # Câu kết thúc thì nghỉ thêm 0.4s, giống giọng đọc thật
            pause = 0.4 * sum(1 for x in self.words[:i] if x.endswith((".", "!", "?")))
            yield {"type": "WordBoundary", "offset": int((i * 0.35 + pause) * 1e7), "duration": int(0.3 * 1e7),
                   "text": w.strip(".,!?;:")}


edge_tts.Communicate = FakeCommunicate


# ---------- ffmpeg / ffprobe giả: ghi lại lệnh + mã băm ảnh đầu vào + nội dung phụ đề ----------
def fake_run(cmd, check=False, **kw):
    entry = ["RUN", list(cmd)]
    inputs = [cmd[i + 1] for i, a in enumerate(cmd[:-1]) if a == "-i"]
    entry.append([md5(p) if os.path.exists(p) and p.endswith((".jpg", ".png")) else None for p in inputs])
    for a in cmd:
        if isinstance(a, str) and a.startswith("ass='"):
            with open(a[5:-1].replace("\\:", ":"), encoding="utf-8") as f:
                entry.append(f.read())
        if isinstance(a, str) and "concat" in cmd and a.endswith(".txt") and os.path.exists(a):
            with open(a, encoding="utf-8") as f:
                entry.append(f.read())
    records.append(entry)
    with open(cmd[-1], "wb") as f:
        f.write(b"\x00")
    return subprocess.CompletedProcess(cmd, 0)


def fake_check_output(cmd, text=False, **kw):
    records.append(["PROBE", list(cmd)])
    return "27.07"


subprocess.run = fake_run
subprocess.check_output = fake_check_output


def run_pipeline() -> dict:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        runpy.run_path(os.path.join(ROOT, "bot.py"), run_name="__main__")

    from pipeline.images.filters import _has_bad_visual_tag, _is_suspect_image_url
    from pipeline.script_format import extract_stories_info
    from pipeline.subtitles import create_ass_from_script, create_srt_from_script
    from pipeline.tts import prepare_text_for_tts

    records.append(["tts_text", prepare_text_for_tts(
        "OpenAI and xAI spent $5B on GPUs - 20% more... The CEO said APIs and LLMs matter.Really")])
    records.append(["suspect", [_is_suspect_image_url(u, story_context=c) for u, c in [
        ("https://x.com/robot.jpg", ""), ("https://x.com/openai-logo.jpg", "claude is great"),
        ("https://x.com/desk.jpg", "claude is great"), ("https://x.com/street-art.png", "")]]])
    records.append(["badtag", [_has_bad_visual_tag(t) for t in ("laptop desk", "sushi roll", "neon glow", "")]])
    srt = os.path.join(TMP, "direct.srt")
    create_srt_from_script("One two three four five. Six seven eight nine ten!", 6.0, srt)
    with open(srt, encoding="utf-8") as f:
        records.append(["srt", f.read()])
    ass = os.path.join(TMP, "direct.ass")
    create_ass_from_script("AI chips cost $5 billion and GPUs ship 20% faster in 2026.", 5.0, ass)
    with open(ass, encoding="utf-8") as f:
        records.append(["ass_no_timings", f.read()])
    records.append(["parsed", extract_stories_info(GEMINI_TEXT, [{"link": "https://fallback/1"}])])
    # Thời gian chạy trong log ("in 3.2s") thay đổi mỗi lần nên không so
    stdout = [re.sub(r"\bin \d+\.\d+s\b", "in <t>s", line) for line in buf.getvalue().splitlines()]
    return {"records": norm(records), "stdout": norm(stdout)}


def first_diff(old: dict, new: dict) -> str:
    for key in ("stdout", "records"):
        a, b = old.get(key, []), new.get(key, [])
        for i, (x, y) in enumerate(zip(a, b)):
            if x != y:
                return (f"{key}[{i}] khác:\n  TRƯỚC: {json.dumps(x, ensure_ascii=False)[:800]}\n"
                        f"  SAU:   {json.dumps(y, ensure_ascii=False)[:800]}")
        if len(a) != len(b):
            return f"{key}: số dòng {len(a)} -> {len(b)}"
    return ""


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        result = run_pipeline()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    if "--update" in sys.argv:
        with open(EXPECTED, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=1, ensure_ascii=False)
        print(f"Đã chụp ảnh chuẩn: {len(result['records'])} bản ghi -> {EXPECTED}")
        return 0
    if not os.path.exists(EXPECTED):
        print("Chưa có ảnh chuẩn. Chạy với --update trên code chưa sửa trước.")
        return 2
    with open(EXPECTED, encoding="utf-8") as f:
        expected = json.load(f)
    with open(ACTUAL, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1, ensure_ascii=False)
    diff = first_diff(expected, result)
    if not diff:
        print(f"GIỐNG HỆT ({len(result['records'])} bản ghi): hành vi không đổi")
        return 0
    print(f"KHÁC ảnh chuẩn (chi tiết đầy đủ: {ACTUAL})\n{diff}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
