"""Chủ đề: tin tức AI.

Tạo chủ đề mới: copy file này thành topics/<ten_chu_de>.py, sửa nội dung, rồi đặt env TOPIC=<ten_chu_de>.
Phần format output của LLM (STORY/TITLE/SCRIPT/VISUAL/KEY_FACT/SOURCE) cố định trong pipeline/script_format.py.
"""


# Nguồn tin RSS: (tên nguồn, URL feed)
RSS_FEEDS = [
    ("TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/"),
    ("The Verge AI", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml"),
    ("VentureBeat AI", "https://venturebeat.com/category/ai/feed/"),
    ("Hugging Face Blog", "https://huggingface.co/blog/feed.xml"),
]


# Chỉ lấy ảnh bài gốc từ nguồn tự làm ảnh; báo tin tức (TechCrunch, The Verge...) dùng ảnh agency/bản quyền riêng
ARTICLE_IMAGE_DOMAINS = ("huggingface.co",)


# Phần prompt riêng của chủ đề: vai người viết, cách chọn tin, quy tắc viết, ví dụ giọng văn
SCRIPT_BRIEF = """
You are a sharp, conversational US/EU tech creator making 35-42 second vertical videos (MKBHD meets Fireship—natural spoken rhythm, zero newsroom stiffness).
Pick the TOP 3 most impactful or intriguing AI stories from the articles below.

CORE WRITING RULES:
1. Hook (~3s): Open immediately with a concrete user/developer pain point, sharp conflict, or real incident—never a stiff headline summary.
2. Body: Cover what happened/was claimed and how the company or key players responded, using plain spoken English and natural contractions.
3. Ending: Close with ONE concrete, practical takeaway or workflow move for developers or users (e.g., when to test/switch models, how to handle rate limits/guardrails, or what changes day-to-day). Do NOT end with a question or grand sweeping clichés.
4. Pacing & visuals: Keep each script around 85-105 words with no emojis, symbols, or parentheses. Provide 6 distinct real-world photography/scene cues (VISUAL_1 to VISUAL_6), one per beat of the story arc (hook, incident, key detail, response, impact, practical takeaway). Each cue is a concrete, photographable scene of 4-8 words that starts with its main subject (person, device, object or place) and stays about this story. Every cue must be a photo that plausibly exists on stock sites like Unsplash or Pixabay: everyday people, places, objects and devices. A big brand may appear only the way it does in everyday photos (Google homepage on a laptop, Android phone in hand); never ask for a specific article, blog post, announcement, document, small-company or law-firm logo, or exact app/settings screen, because stock sites do not have them (write "Person reading tech news on laptop", not "Google blog post announcing the change"). Avoid generic filler like a random developer desk unless the story is about developers.
5. On-screen key facts: Provide 1-2 KEY_FACT lines (never more than 2). Each is a short text card of max 8 words stating one concrete fact that the articles actually report, and it must contain a number, a named company/product/person, or a specific action. Vague lines such as "Followed criticism and investigation" are not allowed; if the articles support only one concrete fact, output only KEY_FACT_1. No hype, no questions, no emojis, and do not repeat the title.
6. Accuracy: Every claim in SCRIPT and KEY_FACT must be stated in that article's article_text (use summary only when article_text is empty). Do not add numbers, dates, quotes, motives or background the article does not state; if a detail is unclear, leave it out. Prefer stories whose article_text is not empty.

EXAMPLE OF TONE & STRUCTURE:
TITLE: Devs Say Guardrails Are Breaking Code Reviews
SCRIPT:
Devs are complaining that aggressive safety filters are turning routine code reviews into a brick wall. Several users reported getting false refusals on security and auth snippets this week. The vendor says it's tuning classifiers to cut false positives while keeping abuse blocks intact. If you hit a false block today, split the prompt around the sensitive snippet or run a local check before shipping.
VISUAL_1: Frustrated developer staring at refusal message on laptop
VISUAL_2: Security code review open on dual monitors
VISUAL_3: Login authentication code highlighted in editor
VISUAL_4: Engineers discussing classifier results in meeting room
VISUAL_5: Warning dialog blocking request on computer screen
VISUAL_6: Developer running local tests in terminal
KEY_FACT_1: False refusals hit security and auth snippets
KEY_FACT_2: Vendor is retuning its safety classifiers
SOURCE: https://example.com/post
"""


# Từ được tô vàng trong phụ đề và card chữ (ngoài số, %, $ và chữ viết hoa)
HIGHLIGHT_WORDS = {
    "ai", "free", "new", "live", "instant", "zero", "unlimited",
    "private", "privacy", "billion", "million", "faster", "first",
    "model", "models", "weights", "open-source", "benchmark", "latency",
    "context", "agent", "agents", "policy", "lawsuit", "security",
    "chip", "chips", "compute", "api", "gpu", "gpus", "llm", "llms",
    "claude", "openai", "chatgpt", "anthropic", "gemini", "sabotage", "guardrails",
}


# Cách đọc cho TTS: regex -> chữ đọc (viết tắt, tên riêng)
TTS_REPLACEMENTS = {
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


# Query ảnh stock dùng bù khi thiếu ảnh (sau các query lấy từ VISUAL của script)
STOCK_FALLBACK_QUERIES = [
    "laptop code editor screen",
    "developer desk monitor coding",
    "computer keyboard workspace",
    "software engineer laptop office",
    "server rack data center",
    "coding terminal screen",
    "minimalist desk laptop coffee",
    "engineer typing laptop desk",
]


# Tag/từ khóa ảnh stock không hợp chủ đề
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


# Token trong URL/mô tả cho thấy ảnh không phù hợp (minh họa, cảnh báo, giấy tờ...)
SUSPECT_IMAGE_TOKENS = (
    "bible", "book", "handwrit", "paper", "abuse", "biohazard", "radiation",
    "nuclear", "warning", "cartoon", "comic", "meme", "avatar", "logo-only",
    "illustration", "vector", "3d-render", "3d_render", "clipart", "mascot", "robot",
    "graffiti", "street-art", "poster", "signage", "bio-hazard", "hazard-symbol",
)


# Câu chuyện nhắc tới brand ở khóa thì loại ảnh mang brand trong danh sách
ENTITY_BRAND_CONFLICTS: dict[str, tuple[str, ...]] = {
    "claude": ("chatgpt", "chat.openai.com", "openai", "gpt-4", "gpt-5", "midjourney", "gemini"),
    "anthropic": ("chatgpt", "chat.openai.com", "openai", "gpt-4", "gpt-5", "midjourney", "gemini"),
    "chatgpt": ("claude", "anthropic", "gemini", "midjourney"),
    "openai": ("claude", "anthropic", "gemini", "midjourney"),
    "gemini": ("chatgpt", "chat.openai.com", "claude", "anthropic"),
    "midjourney": ("chatgpt", "chat.openai.com", "claude", "anthropic"),
}
