import math
import re

from pipeline.fact_check import _find_article
from pipeline.video_check import check_video

_WORD_VALUES = {
    w: i
    for i, w in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
        "seventeen eighteen nineteen".split()
    )
}
_WORD_VALUES.update({w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), start=2)})
_MULTIPLIERS = {"hundred": 100, "thousand": 10**3, "million": 10**6, "billion": 10**9, "trillion": 10**12}
# "18M", "1.5B", "$20K"
_SUFFIXES = {"k": 10**3, "m": 10**6, "mn": 10**6, "b": 10**9, "bn": 10**9, "t": 10**12}
# Bậc số nói không kèm số: "billions in smuggled chips", "a multi-billion deal"
_BARE_SCALES = {**{f"{w}s": v for w, v in _MULTIPLIERS.items()}, **{w: v for w, v in _MULTIPLIERS.items() if w != "hundred"}}
_TOKEN = re.compile(r"\d[\d,]*(?:\.\d+)?[a-z]*|[a-z]+")
# Từ làm tròn đứng trước con số -> bài gốc được có số trong khoảng (tỉ lệ so với số video nói): "nearly 500,000" khi bài ghi
# 490,074 là đúng (14/12 tin Anthropic bị REJECT vì so khớp tuyệt đối). Lệch tối đa 5%, theo đúng chiều của từ
_APPROX_BOUNDS = {
    **dict.fromkeys(("nearly", "almost", "just under"), (0.95, 1.0)),
    **dict.fromkeys(("over", "more than", "just over"), (1.0, 1.05)),
    **dict.fromkeys(("about", "around", "roughly", "approximately"), (0.95, 1.05)),
}

# Tin về tội phạm, bạo lực, cái chết hay đời tư người thật: nói sai là rủi ro pháp lý, luôn chờ duyệt tay.
# Không gồm kiện tụng / cáo buộc / fraud: tin công nghệ thường có (kiện bản quyền, startup chống gian lận, "critics accused"),
# fact-check đã giữ cách nói "allegedly"; 10/12 3/5 tin bị HOLD vì "fraud", "accused" dù review thấy đăng được
SENSITIVE_PATTERN = re.compile(
    r"\b(indict\w*|charged with|criminal|arrest\w*|prosecut\w*|convict\w*|guilty|smuggl\w*|spy|spies|spying|espionage|"
    r"affair|harass\w*|assault\w*|murder\w*|suicide|shoot(?:ing|ings|er|ers)|killed|died|death|prison|jail\w*|scandal\w*)\b",
    re.IGNORECASE,
)


def _number_mentions(text: str) -> list[tuple[str, float, bool, tuple[float, float]]]:
    """Các con số trong text, viết bằng số hay bằng chữ ("eighteen million", "two point five billion"):
    (cụm chữ gốc, giá trị, True nếu là bậc số không kèm số như "billions", khoảng làm tròn theo từ đứng trước)."""
    # "a billion-dollar market" nói quy mô, không phải con số: tính như "billions"
    text = re.sub(r"\b(?:an?\s+)?(?:multi-?)?(hundred|thousand|million|billion|trillion)-dollar", r"\1s dollar", text, flags=re.IGNORECASE)
    tokens = _TOKEN.findall(text.lower().replace("-", " "))
    mentions = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        before = tokens[max(0, i - 2):i]
        bounds = _APPROX_BOUNDS.get(" ".join(before)) or _APPROX_BOUNDS.get(" ".join(before[-1:]), (1.0, 1.0))
        digits = re.fullmatch(r"(\d[\d,]*(?:\.\d+)?)([a-z]*)", tok)
        if digits:
            value = float(digits.group(1).replace(",", ""))
            j = i + 1
            if digits.group(2) in _SUFFIXES:
                value *= _SUFFIXES[digits.group(2)]
            elif j < len(tokens) and tokens[j] in _MULTIPLIERS:
                value *= _MULTIPLIERS[tokens[j]]
                j += 1
            mentions.append((" ".join(tokens[i:j]), value, False, bounds))
            i = j
            continue
        # "half a million": thiếu nhánh này thì đọc thành "a million" (14/12 tin Anthropic)
        half = tok == "half" and tokens[i + 1:i + 2] in (["a"], ["an"]) and i + 2 < len(tokens) and tokens[i + 2] in _MULTIPLIERS
        if tok in _WORD_VALUES or half or (tok in ("a", "an") and i + 1 < len(tokens) and tokens[i + 1] in _MULTIPLIERS):
            j, total, current = i, 0.0, 0.0
            if half:
                current, j = 0.5, i + 2
            elif tok in ("a", "an"):
                current, j = 1.0, i + 1
            while j < len(tokens):
                w = tokens[j]
                if w in _WORD_VALUES:
                    current += _WORD_VALUES[w]
                elif w == "hundred":
                    current = (current or 1) * 100
                elif w in _MULTIPLIERS:
                    total += (current or 1) * _MULTIPLIERS[w]
                    current = 0.0
                elif w == "point" and j + 1 < len(tokens) and _WORD_VALUES.get(tokens[j + 1], 10) < 10:
                    k, fraction = j + 1, ""
                    while k < len(tokens) and _WORD_VALUES.get(tokens[k], 10) < 10:
                        fraction += str(_WORD_VALUES[tokens[k]])
                        k += 1
                    current += float(f"0.{fraction}")
                    j = k
                    continue
                else:
                    break
                j += 1
            label = " ".join(tokens[i:j])
            # "one" đứng riêng thường không phải con số ("one of the", "no one")
            if label != "one":
                mentions.append((label, total + current, False, bounds))
            i = j
            continue
        if tok in _BARE_SCALES:
            mentions.append((tok, _BARE_SCALES[tok], True, bounds))
        i += 1
    return mentions


def _unsupported_numbers(published: str, source: str) -> list[str]:
    """Con số video nói mà bài gốc không có (ngày 09/12 hook nói "billions" và "three men", bài không có cả hai)."""
    source_mentions = _number_mentions(source)
    values = [v for _, v, bare, _ in source_mentions if not bare]
    bare_scales = {v for _, v, bare, _ in source_mentions if bare}
    unsupported = []
    for label, value, bare, (low, high) in _number_mentions(published):
        if bare:
            ok = value in bare_scales or any(value <= x < value * 1000 for x in values)
        else:
            ok = any(math.isclose(value, x) or low * value <= x <= high * value for x in values)
        if not ok and label not in unsupported:
            unsupported.append(label)
    return unsupported


def _check_text(story: dict, articles: list[dict]) -> tuple[list[str], list[str]]:
    """(lý do REJECT, lý do HOLD) từ chữ của video: fact-check báo sai / không đọc được trả lời hoặc con số bài không có
    -> REJECT; fact-check không gọi được (lỗi API, hết hạn mức) hoặc chủ đề nhạy cảm -> HOLD (nội dung có thể đúng, cần người xem)."""
    reject, hold = [], []
    fact_check = story.get("fact_check", "")
    if fact_check.startswith("UNAVAILABLE"):
        hold.append(f"fact-check {fact_check}")
    elif not fact_check.startswith(("OK", "FIXED")):
        reject.append(f"fact-check {fact_check or 'missing'}")
    published = "\n".join([story["title"], story["script"], *(story.get("key_facts") or []), story.get("comment", "")])
    article = _find_article(story["source_url"], articles) or {}
    source = "\n".join(article.get(k) or "" for k in ("title", "summary", "article_text"))
    unsupported = _unsupported_numbers(published, source)
    if unsupported:
        reject.append("numbers not in the article: " + ", ".join(unsupported))
    sensitive = sorted({m.group(0).lower() for m in SENSITIVE_PATTERN.finditer(published)})
    if sensitive:
        hold.append("sensitive topic: " + ", ".join(sensitive))
    return reject, hold


def publish_gate(story: dict, articles: list[dict], mp4_path: str) -> tuple[str, list[str]]:
    """Cổng tự đăng -> (kết quả, lý do). REJECT: nội dung nhiều khả năng sai, không upload; HOLD: upload private chờ duyệt tay
    (chủ đề nhạy cảm, hoặc cổng không chấm được); PASS: được tự đăng. Đang chạy song song với review tay để so kết quả,
    chưa tự hẹn giờ đăng."""
    reject, hold = [], []
    for name, check in (("text", lambda: _check_text(story, articles)), ("video", lambda: check_video(mp4_path, story))):
        # Lỗi trong cổng là chưa chấm được, không phải nội dung sai: chờ duyệt tay
        try:
            r, h = check()
        except Exception as exc:
            r, h = [], [f"{name} check error ({type(exc).__name__}: {exc})"]
        reject += r
        hold += h
    if reject:
        return "REJECT", reject + hold
    if hold:
        return "HOLD", hold
    return "PASS", []
