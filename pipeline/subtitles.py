import re

from topics import topic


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


def _build_timed_chunks(script_text: str, duration: float, words_per_chunk: int = 3) -> list[tuple[float, float, list[str]]]:
    words = [w.strip() for w in script_text.strip().split() if w.strip()]
    if not words:
        return []

    raw_chunks = [words[i : i + words_per_chunk] for i in range(0, len(words), words_per_chunk)]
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
    header = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,DejaVu Sans,52,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,"
        "-1,0,0,0,100,100,0,0,1,3,2,2,70,70,150,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events = []
    for start_t, end_t, c_words in timed_chunks:
        tokens = []
        for raw_w in c_words:
            tok = _sanitize_ass_token(raw_w)
            if not tok:
                continue
            if _is_highlight_word(tok):
                tokens.append(f"{{\\c&H0000FFFF&}}{tok}{{\\c&H00FFFFFF&}}")
            else:
                tokens.append(tok)
        if tokens:
            events.append(f"Dialogue: 0,{_format_ass_time(start_t)},{_format_ass_time(end_t)},Default,,0,0,0,,{' '.join(tokens)}")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(events) + "\n")


def create_ass_from_script(
    script_text: str,
    duration: float,
    ass_path: str,
    words_per_chunk: int = 3,
    word_timings: list[tuple[float, float, str]] | None = None,
) -> None:
    if word_timings:
        timed_chunks: list[tuple[float, float, list[str]]] = []
        for i in range(0, len(word_timings), words_per_chunk):
            group = word_timings[i : i + words_per_chunk]
            start_t = group[0][0]
            end_t = group[-1][1]
            if i + words_per_chunk < len(word_timings):
                next_start = word_timings[i + words_per_chunk][0]
                end_t = max(end_t, min(next_start, end_t + 0.12))
            else:
                end_t = max(end_t, min(duration, end_t + 0.25))
            timed_chunks.append((start_t, end_t, [g[2] for g in group]))
        _write_ass_from_timed_chunks(timed_chunks, ass_path)
        return

    timed_chunks = _build_timed_chunks(script_text, duration, words_per_chunk=words_per_chunk)
    _write_ass_from_timed_chunks(timed_chunks, ass_path)


def create_srt_from_script(script_text: str, duration: float, srt_path: str, words_per_chunk: int = 3) -> None:
    timed_chunks = _build_timed_chunks(script_text, duration, words_per_chunk=words_per_chunk)
    if not timed_chunks:
        return

    lines = []
    for idx, (start_t, end_t, c_words) in enumerate(timed_chunks, start=1):
        lines.extend([str(idx), f"{_format_srt_time(start_t)} --> {_format_srt_time(end_t)}", " ".join(c_words), ""])
    with open(srt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
