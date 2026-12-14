import re

from pipeline.llm import generate_text
from pipeline.script_format import HOOK_MAX_WORDS, extract_stories_info

# Fact-check dùng model mạnh hơn model viết script: 3.5 Flash-Lite bỏ sót cả lỗi đã có quy tắc trong prompt
# (11-12/12 review loại 4/7 video PASS: nguyên nhân bài không nói, tiêu đề nói quá, gắn mốc thời gian sai sự việc)
FACT_CHECK_MODEL = "gemini-3.8-flash"

REVIEW_PROMPT = """
You are a strict fact-checker and editor for a short news video. Compare the DRAFT with the ARTICLE.

Fix only these problems:
- A claim in TITLE, SCRIPT, KEY_FACT or COMMENT that the ARTICLE does not state.
- Overstated certainty, scope or defaults (an opt-out setting described as something that "won't happen anymore", "may have" turned into "did").
- Wrong timing: something the ARTICLE says is coming, rolling out, planned or arriving soon described as available now, or an instruction viewers cannot follow yet ("open the app and tap the new tab" when the ARTICLE says the redesign is coming first to some users).
- A date, deadline, time frame or number attached to a different event than the one the ARTICLE ties it to ("hopes to resume construction in the first quarter" when the ARTICLE says it hopes to close new financing in the first quarter and the pause may last into next year).
- Understated certainty or scope: a hedge the ARTICLE does not use ("may have been exposed" when the ARTICLE says "exposed"), or an action limited to some users when the ARTICLE says it applies to all.
- A missing hedge or attribution the ARTICLE uses ("may have", "reportedly", "the company says").
- Advice or an instruction to viewers that the ARTICLE does not give ("review your portfolio before trading", "if you manage teen accounts, review safety settings"): delete it.
- A cause or link the ARTICLE does not state ("breached by AI" when attackers only may have used AI tools).{hook_problem}

Change only the words needed to fix these problems. Do not rewrite a sentence that is already accurate, do not add sentences, and do not change style, hook or ending for any other reason. Keep the same voice, short spoken sentences, contractions, and length within 10 words of the draft, except when you delete an unsupported claim. When a claim is not in the ARTICLE, delete it (the whole sentence if needed) instead of filling the gap with a point the script already makes. The first sentence is the hook and must stay at 10 words or fewer: when it needs a fix, drop less important words to make room instead of lengthening it. Never make a sentence repeat a phrase or point that another sentence already makes. Never add facts that are not in the ARTICLE. The last SCRIPT sentence is a question to viewers: keep it, and fix it only when it states or implies something the ARTICLE does not; a fixed question must still let viewers answer by picking a side, never a generic one like "What do you think of this?". If nothing needs fixing, return the draft unchanged.

Output exactly this, in plain text with no Markdown, with every line even when it is unchanged:
VERDICT: OK or FIXED
CHANGE: <what was wrong and how you fixed it, under 15 words; one line per change; omit when OK>
TITLE: <title>
SCRIPT:
<script>
KEY_FACT_1: <fact>
KEY_FACT_2: <optional second fact>
COMMENT: <comment>

ARTICLE
Title: {article_title}
Summary: {article_summary}
Text:
{article_text}

DRAFT
TITLE: {title}
SCRIPT:
{script}
{key_facts}
COMMENT: {comment}
""".strip()


def _find_article(source_url: str, articles: list[dict]) -> dict | None:
    def norm(url: str) -> str:
        return url.split("?", 1)[0].rstrip("/").lower()
    return next((a for a in articles if norm(a.get("link", "")) == norm(source_url)), None)


def review_story(story: dict, articles: list[dict]) -> dict:
    """Gemini đọc lại 1 story so với chữ thân bài và sửa chỗ sai/nói quá; lỗi hoặc kết quả bất thường thì giữ bản gốc."""
    article = _find_article(story["source_url"], articles)
    if not article or not (article.get("article_text") or article.get("summary")):
        print(f"[WARN] Fact-check skipped for {story['title']!r}: source article text not found")
        return {**story, "fact_check": "SKIPPED (no article text)"}

    # Gemini viết script hay để câu mở đầu 11-13 từ dù prompt đòi tối đa 10; đếm sẵn số từ vì model đếm từ không chính xác
    first_sentence = re.match(r"(.+?[.!?])(?:\s|$)", story["script"])
    hook_words = len(first_sentence.group(1).split()) if first_sentence else 0
    hook_problem = (
        f"\n- The first sentence (the hook) has {hook_words} words: shorten it to {HOOK_MAX_WORDS} words or fewer by "
        "dropping less important words, keeping the company or product name and the main fact."
        if hook_words > HOOK_MAX_WORDS
        else ""
    )
    prompt = REVIEW_PROMPT.format(
        hook_problem=hook_problem,
        article_title=article.get("title", ""),
        article_summary=article.get("summary", ""),
        article_text=article.get("article_text") or "(not available)",
        title=story["title"],
        script=story["script"],
        key_facts="\n".join(f"KEY_FACT_{k}: {f}" for k, f in enumerate(story.get("key_facts") or [], 1)),
        comment=story.get("comment", ""),
    )
    # Reply sai format -> hỏi lại 1 lần; vẫn sai thì giữ bản nháp (cổng tự đăng giữ video lại)
    for attempt in (1, 2):
        try:
            reply = generate_text(prompt, temperature=0, model=FACT_CHECK_MODEL)
        except Exception as exc:
            # Lỗi API / hết hạn mức: chưa kiểm tra được, không quay về model yếu hơn -> cổng giữ video chờ duyệt tay
            print(f"[WARN] Fact-check failed for {story['title']!r} ({type(exc).__name__}); keeping the draft")
            return {**story, "fact_check": f"UNAVAILABLE ({type(exc).__name__})"}

        verdict = re.search(r"^VERDICT:\s*(OK|FIXED)\b", reply, flags=re.MULTILINE | re.IGNORECASE)
        # Gemini đôi khi chép nguyên câu mới vào CHANGE -> cắt ngắn cho log/Telegram dễ đọc
        changes = [
            c if len(c) <= 140 else c[:137].rstrip() + "..."
            for c in (m.group(1).strip() for m in re.finditer(r"^CHANGE:\s*(.+)$", reply, flags=re.MULTILINE))
        ]
        # Dùng lại parser chính; SOURCE thêm vào để đánh dấu story đầy đủ
        parsed = extract_stories_info(f"STORY 1\n{reply}\nSOURCE: {story['source_url']}", articles)
        old_words = len(story["script"].split())
        new_words = len(parsed[0]["script"].split()) if parsed else 0
        if not verdict:
            problem = "no VERDICT line"
        elif not parsed:
            problem = "reply could not be parsed"
        elif new_words < old_words * 0.6:
            # Cắt quá nhiều = bản nháp có nhiều chi tiết bài không nói; không hỏi lại vì lần sau có thể dễ dãi hơn
            # (09/12 tin Microsoft: lần 1 cắt 64 -> 37 từ, lần 2 chỉ sửa 1 chỗ, tiêu đề nói quá vẫn lọt)
            print(f"[WARN] Fact-check for {story['title']!r} cut the script from {old_words} to {new_words} words; keeping the draft")
            return {**story, "fact_check": f"FAILED (too many unsupported claims, {old_words} -> {new_words} words)"}
        else:
            break
        # In cả reply để tìm nguyên nhân sai format (chưa rõ)
        print(f"[WARN] Fact-check reply for {story['title']!r} looks malformed ({problem}), attempt {attempt}/2:\n{reply[:1000]}")
    else:
        print(f"[WARN] Fact-check for {story['title']!r} gave no usable reply; keeping the draft")
        return {**story, "fact_check": "FAILED (kept draft)"}

    if verdict.group(1).upper() == "OK":
        print(f"[INFO] Fact-check {story['title']!r}: OK")
        return {**story, "fact_check": "OK"}

    fixed = parsed[0]
    # Reply thiếu dòng TITLE/KEY_FACT thì parser trả tên mặc định "Story N" / list rỗng -> giữ của bản nháp
    title = fixed["title"] if re.search(r"^TITLE:[ \t]*\S", reply, flags=re.MULTILINE) else story["title"]
    key_facts = fixed["key_facts"] or story.get("key_facts") or []
    comment = fixed["comment"] or story.get("comment", "")
    print(f"[INFO] Fact-check {story['title']!r}: FIXED ({len(changes)} change(s)) -> {title!r}")
    for change in changes:
        print(f"[INFO]   - {change}")
    return {
        **story,
        "title": title,
        "script": fixed["script"],
        "key_facts": key_facts,
        "comment": comment,
        "fact_check": "FIXED: " + "; ".join(changes) if changes else "FIXED",
    }
