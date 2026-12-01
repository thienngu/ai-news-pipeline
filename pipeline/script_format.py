import json
import re

from topics import topic


# Format output cố định mà extract_stories_info đọc được; đổi ở đây phải sửa cả parser bên dưới
SCRIPT_FORMAT_RULES = """
STRICT FORMATTING RULES:
- No intro or outro text. No Markdown symbols (*, **, #, ---, `). Plain text only.
- Use this exact template for STORY 1, STORY 2, and STORY 3:

STORY 1
TITLE: <Under 55 characters, clear and non-clickbait>

SCRIPT:
<Spoken script ready for TTS>

VISUAL_1: <Hook scene>
VISUAL_2: <Incident/claim scene>
VISUAL_3: <Key detail scene>
VISUAL_4: <Response/update scene>
VISUAL_5: <Impact scene>
VISUAL_6: <Practical workflow/takeaway scene>
KEY_FACT_1: <Concrete on-screen fact, max 8 words>
KEY_FACT_2: <Optional second concrete fact, max 8 words; omit this line if there is none>
SOURCE: <Source URL>
"""


def build_script_prompt(articles: list[dict]) -> str:
    """Prompt = phần riêng của chủ đề (topics/*.SCRIPT_BRIEF) + format cố định + danh sách bài."""
    articles_payload = json.dumps(articles, ensure_ascii=False, indent=2)
    return f"{topic.SCRIPT_BRIEF.strip()}\n\n{SCRIPT_FORMAT_RULES.strip()}\n\nArticles:\n{articles_payload}"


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
        if not source_match:
            # SOURCE là dòng cuối mỗi story: thiếu nó nghĩa là output bị cắt giữa chừng -> không render story dở dang
            print(f"[WARN] Skipping {title!r}: no SOURCE line (LLM output likely cut off)")
            continue
        source_url = source_match.group(1).strip()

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
