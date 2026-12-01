import re

from topics import topic

# Từ không nên đứng cuối một dòng phụ đề: ngắt ngay sau chúng làm câu bị treo ("public data for")
DANGLING_WORDS = {
    "a", "an", "the", "to", "of", "for", "and", "or", "but", "in", "on", "at", "by", "with", "from", "as",
    "is", "are", "was", "were", "be", "its", "their", "your", "our", "his", "her", "that", "this", "these",
    "those", "into", "about", "than", "if", "when", "how",
}
MAX_CHUNK_CHARS = 24
_SENTENCE_END_RE = re.compile(r"[.!?][\"'”’)\]]*$")
_CLAUSE_END_RE = re.compile(r"[,;:—–][\"'”’)\]]*$")


def _format_srt_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    ms = int(round((seconds - int(seconds)) * 1000))
    total_sec = int(seconds)
    return f"{total_sec // 3600:02d}:{(total_sec % 3600) // 60:02d}:{total_sec % 60:02d},{ms:03d}"


def _format_ass_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    cs = int(round((seconds - int(seconds)) * 100))
    if cs >= 100:
        seconds += 1.0
        cs = 0
    total_sec = int(seconds)
    return f"{total_sec // 3600}:{(total_sec % 3600) // 60:02d}:{total_sec % 60:02d}.{cs:02d}"


def _is_highlight_word(word: str) -> bool:
    clean = re.sub(r"[^\w$%.-]", "", word)
    if not clean:
        return False
    if re.search(r"[\d$%]", clean):
        return True
    if clean.isupper() and len(clean) >= 2:
        return True
    return clean.lower() in topic.HIGHLIGHT_WORDS


def _highlight_score(word: str) -> int:
    """Độ ưu tiên tô vàng trong 1 cụm phụ đề: số/%/$ > từ khóa chủ đề > chữ viết tắt; 0 = không tô."""
    clean = re.sub(r"[^\w$%.-]", "", word).strip(".-")
    if not clean:
        return 0
    if re.search(r"[\d$%]", clean):
        return 3
    if len(clean) > 2 and clean.lower() in topic.HIGHLIGHT_WORDS:
        return 2
    return 1 if clean.isupper() and len(clean) >= 2 else 0


def _chunk_words(words: list[str], max_words: int = 4) -> list[list[int]]:
    """Chia phụ đề theo cụm nghĩa: ngắt ở dấu câu, tối đa max_words từ / ~24 ký tự, không ngắt sau từ nối."""
    def is_dangling(idx: int) -> bool:
        return re.sub(r"[^\w'$%-]", "", words[idx]).lower() in DANGLING_WORDS

    chunks: list[list[int]] = []
    cur: list[int] = []
    for i, w in enumerate(words):
        cur.append(i)
        n_chars = sum(len(words[j]) for j in cur) + len(cur) - 1
        if _SENTENCE_END_RE.search(w) or i == len(words) - 1:
            chunks.append(cur)
            cur = []
        elif (_CLAUSE_END_RE.search(w) or w in {"—", "–", "-"}) and len(cur) >= 2:
            chunks.append(cur)
            cur = []
        elif len(cur) >= max_words or n_chars >= MAX_CHUNK_CHARS:
            # Đủ dài: ngắt trước các từ nối ở cuối và đẩy chúng sang cụm sau ("and a | law firm" -> "| and a law firm")
            keep = len(cur)
            while keep > 1 and is_dangling(cur[keep - 1]):
                keep -= 1
            chunks.append(cur[:keep])
            cur = cur[keep:]

    # Gộp cụm chỉ có 1 từ (vd "training.") vào cụm trước nếu cụm trước chưa hết câu
    merged: list[list[int]] = []
    for ch in chunks:
        prev_open = merged and not _SENTENCE_END_RE.search(words[merged[-1][-1]])
        if len(ch) == 1 and prev_open and len(merged[-1]) <= max_words:
            merged[-1].extend(ch)
        else:
            merged.append(ch)
    return merged


def _build_timed_chunks(script_text: str, duration: float, words_per_chunk: int = 4) -> list[tuple[float, float, list[str]]]:
    words = [w.strip() for w in script_text.strip().split() if w.strip()]
    if not words:
        return []

    raw_chunks = [[words[k] for k in idxs] for idxs in _chunk_words(words, words_per_chunk)]
    weights = []
    for ch in raw_chunks:
        char_len = sum(max(len(re.sub(r"[^\w]", "", w)), 2) for w in ch)
        pause_bonus = 2.0 if re.search(r"[.!?]$", ch[-1]) else 0.0
        weights.append(char_len + pause_bonus)

    total_w = sum(weights) or float(len(raw_chunks))
    timed: list[tuple[float, float, list[str]]] = []
    elapsed = 0.0
    for idx, (ch_words, w) in enumerate(zip(raw_chunks, weights), start=1):
        seg_dur = duration * (w / total_w)
        start_t = elapsed
        end_t = duration if idx == len(raw_chunks) else elapsed + seg_dur
        elapsed = end_t
        timed.append((start_t, end_t, ch_words))
    return timed


def _sanitize_ass_token(tok: str) -> str:
    cleaned = re.sub(r"[\r\n]+", " ", tok).strip()
    cleaned = cleaned.replace("{", "(").replace("}", ")").replace("\\", "/")
    return cleaned


def _write_ass_from_timed_chunks(timed_chunks: list[tuple[float, float, list[str]]], ass_path: str) -> None:
    if not timed_chunks:
        return
    # Chữ 60px, cách đáy 420px (~22% khung) để tránh vùng tên kênh/caption/nút bấm của Shorts/Reels;
    # WrapStyle 0 cho phép xuống dòng khi cụm dài
    header = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,DejaVu Sans,60,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,"
        "-1,0,0,0,100,100,0,0,1,3,2,2,100,100,420,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events = []
    for start_t, end_t, c_words in timed_chunks:
        clean_tokens = [tok for tok in (_sanitize_ass_token(w) for w in c_words) if tok]
        # Tô vàng tối đa 1 từ mỗi cụm để điểm nhấn không bị loãng
        scores = [_highlight_score(tok) for tok in clean_tokens]
        best = scores.index(max(scores)) if scores and max(scores) > 0 else -1
        tokens = [
            f"{{\\c&H0000FFFF&}}{tok}{{\\c&H00FFFFFF&}}" if k == best else tok
            for k, tok in enumerate(clean_tokens)
        ]
        if tokens:
            events.append(f"Dialogue: 0,{_format_ass_time(start_t)},{_format_ass_time(end_t)},Default,,0,0,0,,{' '.join(tokens)}")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(events) + "\n")


def create_ass_from_script(
    script_text: str,
    duration: float,
    ass_path: str,
    words_per_chunk: int = 4,
    word_timings: list[tuple[float, float, str]] | None = None,
) -> None:
    if word_timings:
        words = [g[2] for g in word_timings]
        groups = _chunk_words(words, words_per_chunk)
        timed_chunks: list[tuple[float, float, list[str]]] = []
        for gi, idxs in enumerate(groups):
            start_t = word_timings[idxs[0]][0]
            end_t = word_timings[idxs[-1]][1]
            if gi + 1 < len(groups):
                next_start = word_timings[groups[gi + 1][0]][0]
                end_t = max(end_t, min(next_start, end_t + 0.12))
            else:
                end_t = max(end_t, min(duration, end_t + 0.25))
            timed_chunks.append((start_t, end_t, [words[k] for k in idxs]))
        _write_ass_from_timed_chunks(timed_chunks, ass_path)
        return

    timed_chunks = _build_timed_chunks(script_text, duration, words_per_chunk=words_per_chunk)
    _write_ass_from_timed_chunks(timed_chunks, ass_path)


def create_srt_from_script(script_text: str, duration: float, srt_path: str, words_per_chunk: int = 4) -> None:
    timed_chunks = _build_timed_chunks(script_text, duration, words_per_chunk=words_per_chunk)
    if not timed_chunks:
        return

    lines = []
    for idx, (start_t, end_t, c_words) in enumerate(timed_chunks, start=1):
        lines.extend([str(idx), f"{_format_srt_time(start_t)} --> {_format_srt_time(end_t)}", " ".join(c_words), ""])
    with open(srt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
