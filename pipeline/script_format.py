import difflib
import json
import re

from pipeline.config import STORY_COUNT
from topics import topic


HOOK_MAX_WORDS = 10

# Format output cố định mà extract_stories_info đọc được; đổi ở đây phải sửa cả parser bên dưới
SCRIPT_FORMAT_RULES = """
STRICT FORMATTING RULES:
- No intro or outro text. No Markdown symbols (*, **, #, ---, `). Plain text only.
- Use this exact template for each of the {story_count} stories, numbered STORY 1 to STORY {story_count}:

STORY 1
TITLE: <Under 55 characters, clear and non-clickbait>

HOOK: <First spoken sentence, 10 words or fewer>

SCRIPT:
<Rest of the spoken script ready for TTS, continuing right after the hook (do not repeat the hook)>

VISUAL_1: <Hook scene>
VISUAL_2: <Scene name for the incident/claim beat>
VISUAL_3: <Scene name for the key detail beat>
VISUAL_4: <Scene name for the response/update beat>
VISUAL_5: <Scene name for the impact beat>
VISUAL_6: <Scene name for the practical takeaway beat>
KEY_FACT_1: <Concrete on-screen fact, max 8 words>
KEY_FACT_2: <Optional second concrete fact, max 8 words; omit this line if there is none>
COMMENT: <Pinned comment from the channel, separate from the script: one short question under 20 words asking viewers' opinion or experience about this story; no facts beyond the script, no links, no emojis>
PERSON: <Full name of the one real person this story is mainly about (a CEO, lawmaker, researcher), spelled exactly as in the article; NONE if the story is about a company or product rather than a person>
SOURCE: <Source URL>
"""

# Tin kênh đã làm: cùng sự kiện mà khác nguồn báo thì link không trùng (14/12 bài TechCrunch về nghiên cứu Tracebit,
# 13/12 đã làm video từ bài The Verge về đúng nghiên cứu đó)
COVERED_RULE = """
ALREADY COVERED: the channel already has videos about the stories below. Do not pick an article about the same event, study or announcement as any of them, even from a different outlet; a new development such as a ruling, a response or new numbers is fine.
"""


def build_script_prompt(articles: list[dict], story_count: int = STORY_COUNT, covered: list[str] | None = None) -> str:
    """Prompt = phần riêng của chủ đề (topics/*.SCRIPT_BRIEF) + format cố định + tin đã làm + danh sách bài."""
    articles_payload = json.dumps(articles, ensure_ascii=False, indent=2)
    prompt = f"{topic.SCRIPT_BRIEF.strip()}\n\n{SCRIPT_FORMAT_RULES.strip()}"
    # Dùng replace thay vì format vì brief có thể chứa dấu ngoặc nhọn
    prompt = prompt.replace("{story_count}", str(story_count))
    prompt = prompt.replace("{scene_names}", ", ".join(topic.SCENE_CATALOG))
    if covered:
        prompt += "\n\n" + COVERED_RULE.strip() + "".join(f"\n- {title}" for title in covered)
    return f"{prompt}\n\nArticles:\n{articles_payload}"


def person_named(story: dict) -> str:
    """PERSON chỉ giữ khi tiêu đề hoặc lời đọc nhắc tên người đó (đủ họ tên hoặc họ): tên chỉ có trong bài thì ảnh mặt người
    hiện ra như thể tin nói về họ (12/12 ảnh Jensen Huang lúc đọc "polyamory and drug use", 14/12 ảnh Dario Amodei
    trong tin khảo sát người dùng Claude)."""
    person = story.get("person", "")
    if not person:
        return ""
    text = f"{story['title']} {story['script']}"
    if person.lower() in text.lower() or re.search(rf"\b{re.escape(person.split()[-1])}\b", text):
        return person
    print(f"[INFO] {story['title']!r}: {person!r} is not named in the title or script; no person photo")
    return ""


def clean_telegram_text(text: str) -> str:
    text = re.sub(r"^\s*[-*_]{3,}\s*$", "", text, flags=re.MULTILINE)
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"[*`]+", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def format_stories(stories: list[dict]) -> str:
    """Story đã kiểm tra -> văn bản gửi Telegram (cùng format với output LLM, thêm dòng FACT-CHECK)."""
    blocks = []
    for i, st in enumerate(stories, start=1):
        lines = [f"STORY {i}", f"TITLE: {st['title']}", "", "SCRIPT:", st["script"], ""]
        lines += [f"VISUAL_{k}: {v}" for k, v in enumerate(st.get("visuals") or [], start=1)]
        lines += [f"KEY_FACT_{k}: {f}" for k, f in enumerate(st.get("key_facts") or [], start=1)]
        lines.append(f"SOURCE: {st['source_url']}")
        if st.get("fact_check"):
            lines.append(f"FACT-CHECK: {st['fact_check']}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _scene_query(name: str, title: str) -> str:
    """Tên cảnh Gemini chọn -> query ảnh stock cố định trong topic.SCENE_CATALOG; tên lạ thì dùng DEFAULT_SCENE."""
    key = re.sub(r"[\s-]+", "_", name.strip().strip(".`'\"").lower())
    if key not in topic.SCENE_CATALOG:
        print(f"[WARN] {title!r}: scene {name!r} is not in SCENE_CATALOG; using {topic.DEFAULT_SCENE!r}")
        key = topic.DEFAULT_SCENE
    return topic.SCENE_CATALOG[key]


def _match_source(url: str, articles: list[dict], title: str) -> str:
    """Link SOURCE Gemini chép -> link bài gần giống nhất: ngày 07/12 nó bỏ mất "we-should-" trong slug Pangram,
    link ra 404 và fact-check bị bỏ qua vì không tìm thấy bài."""
    def norm(u: str) -> str:
        return u.split("?", 1)[0].rstrip("/").lower()

    # Tên miền chính: ngày 10/12 Gemini chép "www.www.theverge.com", so cả host thì không khớp bài nào
    def host(u: str) -> str:
        h = norm(u).split("/")[2] if norm(u).count("/") >= 2 else ""
        return ".".join(h.split(".")[-2:])

    # So phần slug cuối link, cùng tên miền: cả link thì phần chung "https://<site>/<ngày>/" làm 2 bài khác nhau giống tới 0.74
    def slug_ratio(l: str) -> float:
        return difflib.SequenceMatcher(None, norm(url).rsplit("/", 1)[-1], norm(l).rsplit("/", 1)[-1]).ratio()

    links = [a.get("link", "") for a in articles if a.get("link")]
    if not links or norm(url) in {norm(l) for l in links}:
        return url
    same_host = [l for l in links if host(l) == host(url)]
    best = max(same_host, key=slug_ratio, default="")
    if not best or slug_ratio(best) < 0.8:
        print(f"[WARN] {title!r}: SOURCE {url} matches no article link")
        return url
    print(f"[WARN] {title!r}: SOURCE {url} is not an article link; using {best}")
    return best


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
            r"^SCRIPT:[ \t]*\r?\n?(.*?)(?=^\s*(?:HOOK|VISUAL(?:_\d+)?|KEY_FACT(?:_\d+)?|COMMENT|PERSON|SOURCE|STORY\s+\d+)\b|\Z)",
            block,
            flags=re.MULTILINE | re.DOTALL,
        )
        script_body = ""
        if script_match:
            script_body = script_match.group(1).strip()
            script_body = re.sub(r"\n+", " ", script_body)
            script_body = re.sub(r"\s{2,}", " ", script_body).strip()

        # Câu mở đầu viết thành dòng HOOK riêng thì LLM giữ đúng giới hạn số từ hơn (gộp trong SCRIPT nó viết 19-26 từ);
        # lời đọc = HOOK + SCRIPT, bỏ qua nếu SCRIPT đã lặp lại HOOK ở đầu
        hook_match = re.search(r"^HOOK:\s*(.+)$", block, flags=re.MULTILINE)
        hook = hook_match.group(1).strip() if hook_match else ""
        if hook:
            if not script_body.lower().startswith(hook.lower().rstrip(".!?")):
                script_body = f"{hook} {script_body}".strip()
            hook_words = len(hook.split())
            if hook_words > HOOK_MAX_WORDS:
                print(f"[WARN] {title!r}: hook has {hook_words} words (limit {HOOK_MAX_WORDS}): {hook}")

        visual_list = [
            m.group(1).strip()
            for m in re.finditer(r"^VISUAL(?:_\d+)?:\s*(.+)$", block, flags=re.MULTILINE)
            if m.group(1).strip()
        ]
        # VISUAL_1 (khung hình đầu) Gemini tự viết theo hãng/sản phẩm của tin; các cảnh sau là tên trong danh mục
        visual_list = visual_list[:1] + [_scene_query(v, title) for v in visual_list[1:6]]
        visual_hint = visual_list[0] if visual_list else title
        key_facts = [
            m.group(1).strip()
            for m in re.finditer(r"^KEY_FACT(?:_\d+)?:\s*(.+)$", block, flags=re.MULTILINE)
            if m.group(1).strip()
        ][:2]
        comment_match = re.search(r"^COMMENT:\s*(.+)$", block, flags=re.MULTILINE)
        person_match = re.search(r"^PERSON:\s*(.+)$", block, flags=re.MULTILINE)
        person = person_match.group(1).strip().strip(".") if person_match else ""
        # Chỉ tìm ảnh khi tên có nguyên văn trong bài và đủ họ tên: tên LLM tự viết hoặc 1 chữ dễ ra ảnh người khác
        article_texts = " ".join(f"{a.get('title', '')} {a.get('summary', '')} {a.get('article_text', '')}" for a in articles)
        if person.upper() == "NONE" or len(person.split()) < 2 or person.lower() not in article_texts.lower():
            person = ""

        source_match = re.search(r"^SOURCE:\s*(https?://\S+)", block, flags=re.MULTILINE)
        if not source_match:
            # SOURCE là dòng cuối mỗi story: thiếu nó nghĩa là output bị cắt giữa chừng -> không render story dở dang
            print(f"[WARN] Skipping {title!r}: no SOURCE line (LLM output likely cut off)")
            continue
        source_url = _match_source(source_match.group(1).strip(), articles, title)

        if script_body:
            results.append(
                {
                    "title": title,
                    "script": script_body,
                    "visual": visual_hint,
                    "visuals": visual_list,
                    "key_facts": key_facts,
                    "comment": comment_match.group(1).strip() if comment_match else "",
                    "person": person,
                    "source_url": source_url,
                }
            )

    return results
