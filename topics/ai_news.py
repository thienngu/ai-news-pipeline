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


# Khung mô tả / hashtag / tag mà bot soạn sẵn để copy khi đăng YouTube
YOUTUBE_DESCRIPTION_INTRO = "AI news in 30 seconds: what changed and what it means for you."
YOUTUBE_HASHTAGS = "#AI #AInews #tech"
YOUTUBE_TAGS = "AI news, artificial intelligence, tech news, AI in 30"


# Chỉ lấy ảnh bài gốc từ nguồn tự làm ảnh; báo tin tức (TechCrunch, The Verge...) dùng ảnh agency/bản quyền riêng
ARTICLE_IMAGE_DOMAINS = ("huggingface.co",)


# Phần prompt riêng của chủ đề: vai người viết, cách chọn tin, quy tắc viết, ví dụ giọng văn
SCRIPT_BRIEF = """
You are a sharp, conversational US/EU tech creator making 35-42 second vertical videos (MKBHD meets Fireship—natural spoken rhythm, zero newsroom stiffness).
Pick the TOP {story_count} AI stories from the articles below, in this order of priority, and put them in that order:
1. Conflict or accountability involving a well-known company or person: a hearing, lawsuit, regulator or government action, complaint, scandal, resignation or firing, a fight between companies, or a company criticized or caught out. Viewers stay for these, so take every such story first.
2. A story about everyday people's privacy, money, jobs or safety (a data breach, a payout or price change, layoffs).
3. Only when the first two do not fill the list: a new product or feature launch, a tool for work or developers, or a business deal. Viewers swipe past these.
Each story must be the article's own news, the event its headline reports. Never build a story from something the article mentions only as background, such as an earlier breach, lawsuit or launch from past weeks (a partnership article that recalls last month's data breach is a partnership story): viewers would take old news for today's, and the article gives too few details to check it.
Skip stories whose main subject is a physical device or gadget that has just been announced or released (a new AI pendant, wearable, robot or smart speaker): stock photo sites cannot show it yet, so the video would show a different product. Stories about software, apps or features on existing everyday devices (phones, laptops, smartwatches) are fine.

CORE WRITING RULES:
1. Hook (the HOOK line, which is the first spoken sentence; 10 words or fewer): Open with the name of the company, brand or product the story is about (e.g., "Google", "ChatGPT", "AI code reviewers"), then state the single most surprising concrete fact from the article and what it changes for the viewer, with "you" or "your" when the viewer is plausibly affected (rule 8). Never open with a generic rhetorical question or filler such as "Ever feel...", "Have you ever...", "Imagine...", "Today we're talking about...", and never just read the headline.
2. Body: Tell it in this order: the problem, the reaction or pushback, what changed, what it means for the viewer. Keep the payoff (the reversal, answer or result) for the second half; do not give it away in the first two sentences. Say each fact once: never repeat the same number, name or point in two sentences. Use plain spoken American English with natural contractions.
3. Ending: The second-to-last sentence closes the story with what happens next according to the article (a date, a pending decision or vote, the next step), or, if the article gives none, one concrete takeaway it supports; never a prediction, an invented task or a grand sweeping cliché. Tell viewers to do something only when the article itself says what they can do (a setting it names). The last sentence is a short question to viewers, 8 words or fewer, that they can answer by picking a side ("Would you let your garage camera train AI?", "Is a wall enough to fix this?"); it adds no fact the script has not stated. Never ask a generic question like "What do you think?" and never ask viewers to like, follow or subscribe.
Spoken rhythm (the script is read by a text-to-speech voice that cannot add emphasis by itself): most sentences 6-14 words, never more than 20. Create emphasis with short punchy lines, contrasts and an occasional question break ("And the only way out?"), not with adjectives or hype. Use periods, question marks and dashes for pauses; no semicolons, parentheses or lists. Prefer everyday words over corporate jargon (say "separate", not "decouple"; "use", not "leverage").
4. Pacing & visuals: Write the SCRIPT (everything after the HOOK) in 70-90 words, with no emojis, symbols, or parentheses. If the article supports fewer facts, write a shorter script rather than adding anything the article does not state. Provide 6 visual cues (VISUAL_1 to VISUAL_6), one per beat of the story arc (hook, incident, key detail, response, impact, practical takeaway). VISUAL_1 is the opening frame viewers see before deciding to keep watching: a concrete, photographable scene of 4-8 words that starts with the story's main company, product or device the way it appears in everyday photos (e.g., "Google search page on smartphone screen", "ChatGPT app open on phone"; for a small company, the kind of product or device it makes), not people, a crowd or a room; never a specific article, document, small-company logo or exact app screen, because stock sites do not have them. VISUAL_2 to VISUAL_6 must each be exactly one scene name from this list, the one that best fits that beat (repeat a name only when nothing else fits): {scene_names}. Never write your own scene for VISUAL_2 to VISUAL_6: free-form scenes pulled wrong stock photos (foreign-language pages, crypto trading screens, other companies' devices).
5. On-screen key facts: Provide 1-2 KEY_FACT lines (never more than 2). Each is a short text card of max 8 words stating one concrete fact that the articles actually report, and it must contain a number, a named company/product/person, or a specific action. Vague lines such as "Followed criticism and investigation" are not allowed; if the articles support only one concrete fact, output only KEY_FACT_1. No hype, no questions, no emojis, and do not repeat the title.
6. Accuracy: Every claim in TITLE, SCRIPT and KEY_FACT must be stated in that article's article_text (use summary only when article_text is empty). Do not add numbers, dates, quotes, motives or background the article does not state; if a detail is unclear, leave it out. Prefer stories whose article_text is not empty.
7. Keep the article's certainty: if it says "may have", "reportedly", "allegedly", "could", or that someone "says" or "claims" something, keep that hedge and name who said it ("the College Board says the attacker may have used AI tools"). Never turn a possibility, allegation or company claim into a plain fact.
8. Title and hook must be literally true: they may be punchy but not stretch the facts. Do not overstate scope or defaults (a new opt-out setting is not "won't use your data anymore"), do not imply causes the article does not state ("breached by AI" when attackers only may have used AI tools), and use "you/your" only when the viewer is plausibly affected.

EXAMPLE OF TONE & STRUCTURE:
TITLE: Devs Say Guardrails Are Breaking Code Reviews
HOOK: AI code reviewers might be refusing your perfectly safe code.
SCRIPT:
This week, devs reported false refusals on routine security and login snippets. Not malware. Just everyday auth code. Some teams say reviews stalled for hours, right before a release. Others switched tools mid-sprint to keep shipping. The vendor says it's retuning its safety classifiers. The goal? Fewer false blocks, with the same protection against real abuse. It hasn't said when the fix will ship. Would you switch tools over false refusals?
VISUAL_1: Laptop showing AI code review refusal message
VISUAL_2: code_screen
VISUAL_3: padlock_security
VISUAL_4: office_team
VISUAL_5: laptop_desk
VISUAL_6: typing_keyboard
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
    # Gạch nối thay dấu cách: giọng đọc liền "C-E-O", viết "C E O" thì giọng Andrew ngắt từng chữ
    r"\bCEO\b": "C-E-O",
    r"\bGPU\b": "G P U",
    r"\bGPUs\b": "G P U s",
    r"\bAPI\b": "A P I",
    r"\bAPIs\b": "A P I s",
    r"\bLLM\b": "L L M",
    r"\bLLMs\b": "L L M s",
    r"\bAGs\b": "attorneys general",
    r"\bAG\b": "attorney general",
}


# Danh mục cảnh cho VISUAL_2..VISUAL_6: Gemini chỉ được chọn tên cảnh, mỗi cảnh có query ảnh stock cố định.
# Cảnh do Gemini tự viết từng kéo về ảnh sai (trang báo tiếng Thổ/Ý/Pháp, màn hình sàn crypto, laptop Samsung cho tin
# Nvidia) nên không có cảnh tin tức trên điện thoại, biểu đồ chứng khoán, giấy tờ, phòng điều trần.
# Query tối đa 5 từ có nghĩa, tránh từ trong QUERY_STOP_WORDS (pipeline/images/stock.py) và BAD_VISUAL_TAGS
SCENE_CATALOG = {
    "phone_in_hand": "hands holding smartphone",
    "laptop_desk": "laptop office desk",
    "typing_keyboard": "hands typing laptop keyboard",
    "code_screen": "programming code computer screen",
    "video_call": "video call laptop",
    # Văn phòng không người: query "office team" gần như luôn ra ảnh mặt người rõ, người xem tưởng là người được nêu tên trong tin
    # (11/12 tin Google hiện ảnh 4 người lúc "Jeff Klingner stepped down", 09/12 tin DOJ hiện ảnh người họp lúc nói bị cáo)
    "office_team": "empty office desks computers",
    "student_laptop": "student studying laptop",
    "circuit_board": "circuit board macro",
    "computer_chip": "computer processor chip",
    "data_center": "server rack data center",
    "padlock_security": "cybersecurity padlock laptop",
    "dollar_bills": "dollar bills money",
    "us_capitol": "capitol washington dome",
    "supreme_court": "supreme court washington",
    "judge_gavel": "judge gavel courtroom",
}
# Cảnh thay cho tên Gemini viết sai / ngoài danh mục (giữ đúng vị trí nhịp truyện)
DEFAULT_SCENE = "laptop_desk"


# Query ảnh stock dùng bù khi thiếu ảnh (sau các query lấy từ VISUAL của script); ảnh bù hiện ở mọi tin nên chọn
# cảnh công nghệ đời thường, không phải cảnh lập trình (tin Google từng chen ảnh code PHP)
STOCK_FALLBACK_QUERIES = [
    "hands holding smartphone screen",
    "laptop web browser screen",
    "computer keyboard workspace",
    "hands typing laptop keyboard",
    "tablet screen in hands",
    "smartphone on desk next to laptop",
    "minimalist desk laptop coffee",
    "server rack data center",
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


# Sản phẩm/thương hiệu: ảnh stock có tên một sản phẩm mà câu chuyện không nhắc tới thì bị loại
PRODUCT_BRANDS = (
    "deepseek", "chatgpt", "openai", "gemini", "bard", "claude", "anthropic", "copilot", "midjourney",
    "perplexity", "grok", "llama", "mistral", "siri", "alexa", "cortana",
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


# Ảnh stock đã lọt vào video dù sai: chặn bằng code vì Gemini kiểm tra ảnh lúc bắt lúc không.
# Mã ảnh lấy từ tên file trong log (unsp_<pid>_<8 ký tự>_<mã>.jpg / pix_<pid>_<8 ký tự>_<mã>.jpg), ghi "unsplash:<mã>" / "pixabay:<mã>"
BLOCKED_STOCK_PHOTOS: set[str] = {
    "unsplash:CAcYkGIcXB4",  # trang đánh máy khẩu hiệu tiếng Thổ Nhĩ Kỳ, lọt 2 lần với query "document ..."
    "unsplash:Bc_y35IwUHw",  # tờ báo Ý tít "Effetto Covid 19", lọt với query "person reading political news coverage"
    "pixabay:103577",  # laptop Samsung mở đầu tin Nvidia, query "advanced computer chips laboratory desk"
    "unsplash:AzsQPbAfOJs",  # điện thoại hiện bài báo tiếng Pháp, query "smartphone displaying tech news headline"
    "unsplash:mp11_hrQXf8",  # màn hình sàn crypto Binance, query "financial stock chart office monitor"
    "unsplash:Gm01HDZcKRQ",  # đám đông giơ điện thoại ở buổi hòa nhạc, cảnh phone_in_hand (mở đầu tin OpenAI)
    "unsplash:2PL8CD2xzNg",  # lon Red Bull cạnh laptop, cảnh padlock_security / typing_keyboard
    "unsplash:36sBViiRU3I",  # laptop mở trang web bán áo thun, lọt vào tin DoorDash
    "unsplash:XdWkFaHI97c",  # laptop có logo Microsoft, lọt vào tin Apple ngày 07/12 (Gemini loại được 2 lần trước đó)
    "unsplash:pKRNxEguRgM",  # bàn làm việc có ly Starbucks, Gemini nhận nhầm là logo "Anything" và cho mở đầu tin Anything
    "unsplash:k3jAkUXY9iQ",  # màn hình Apple TV+, lọt vào tin Anything
    "unsplash:AgZwKKtFi-k",  # card đồ họa chữ "GEFORCE RTX" và tản nhiệt EVGA, lọt vào tin OpenAI ngày 08/12
    "unsplash:S8uY_eZ7cHo",  # chip Intel Pentium, khung cuối tin Nvidia ngày 08/12
    "unsplash:dvsL7GSPlnE",  # thanh RAM chữ "HYPERX" trong máy tính, khung mở đầu tin Nvidia / DOJ ngày 09/12
    "unsplash:j46DYwOSj_M",  # mặt rõ mấy người châu Á họp bàn, hiện lúc "Defendants face charges" tin DOJ ngày 09/12 (như thể là bị cáo)
    "unsplash:2AkjypCT99E",  # người đội tóc giả luật sư cầm búa (ảnh hóa trang, mặt rõ), lọt vào tin OpenAI ngày 10/12
    "unsplash:YE1XmSKIu1w",  # ảnh đen trắng 2 người đàn ông xem điện thoại (mặt rõ), hiện lúc "bad bots ... fraud" tin Foil ngày 10/12, cũng lọt tin Microsoft 09/12
    "unsplash:KCYPALYiP3o",  # tay cầm iPhone đầy icon app, khung cuối tin Cloudflare ngày 10/12
    "unsplash:oMtJYEbniH8",  # mặt rõ 4 người quanh laptop (cảnh office_team), hiện lúc "Jeff Klingner stepped down" tin Google ngày 11/12
    "unsplash:z5k5vWGh7Nk",  # laptop mở bảng số ca COVID "Total Confirmed 5.102.573" cạnh bản đồ thế giới, lọt cả 2 bước kiểm tra ảnh, tin Chrome ngày 11/12
    "unsplash:d4Kco3u0dDI",  # người trùm mũ trước màn hình code xanh (ảnh "hacker"), hiện lúc nói Klingner tố Google thất hứa, tin Google ngày 11/12
    "pixabay:1184407",  # vận động viên thể dục dụng cụ áo đỏ, hiện lúc "The Nvidia CEO appeared" tin Jensen Huang điều trần ngày 12/12
    "unsplash:Vef6wex_iCA",  # điện thoại hiện app chữ "Record and Edit an Interview on Your Phone", khung mở đầu tin Viking slop ngày 14/12
    "unsplash:js1p6pSZF9E",  # điện thoại cùng app chữ "Record and Edit an Interview on Your Phone", tin Viking slop ngày 14/12
    "unsplash:ckT1WiIC8w4",  # màn hình chữ to "DON'T QUIT." sau laptop, lọt vào tin AI tấn công mạng ngày 14/12
    "unsplash:mUMYtgvULpE",  # màn hình Adobe Lightroom (Library | Develop, biểu đồ histogram), cuối tin virus nhắm coding agent ngày 16/12
    "unsplash:LqYK8bgqCF4",  # MacBook đỏ logo Apple chiếm cả khung, khung mở đầu tin virus nhắm coding agent ngày 16/12
    "unsplash:HA9rKjZcttw",  # 3 iMac logo Apple trên bàn, hiện lúc "brought on extra agents" tin Anthropic ngày 16/12
    "unsplash:szv8Op5Z1uw",  # laptop màn hình chữ mẫu "Mockup.", khung mở đầu tin NYT - Google ngày 16/12
    "unsplash:SrgMu4Fvk7E",  # iPhone hiện tin nhắn "She's late again. Are you still...", tin NYT - Google ngày 16/12
}
