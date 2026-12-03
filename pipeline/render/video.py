import glob
import os
import random
import re
import subprocess
import time

from PIL import Image

from pipeline.config import TMP_DIR
from pipeline.images.pool import collect_photo_pool
from pipeline.layout import _use_full_frame
from pipeline.render.cards import create_fact_card, create_headline_card, create_styled_bg_image
from pipeline.render.segment import render_image_segment
from pipeline.subtitles import DANGLING_WORDS, create_ass_from_script
from pipeline.utils import _make_run_id, _safe_remove, get_audio_duration

# Số shot đầu có card tiêu đề (phần trên khung)
HEADER_SHOTS = 2


def pick_bgm_file(bgm_dir: str = "assets/bgm") -> str | None:
    """Chọn ngẫu nhiên 1 file nhạc nền trong thư mục (nếu có)."""
    if not os.path.isdir(bgm_dir):
        return None
    candidates = []
    for ext in ("*.mp3", "*.wav", "*.m4a", "*.ogg"):
        candidates.extend(glob.glob(os.path.join(bgm_dir, ext)))
    candidates = sorted(set(candidates))
    if not candidates:
        return None
    return random.choice(candidates)


def build_ffmpeg_mux_cmd(
    merged_bg: str,
    mp3_path: str,
    sub_filter: str,
    duration: float,
    out_mp4: str,
    bgm_path: str | None = None,
    bgm_volume: float = 0.06,
) -> list[str]:
    """Tạo lệnh FFmpeg ghép video + phụ đề + voiceover (+ nhạc nền nhỏ nếu có)."""
    fade_start = max(0.0, duration - 1.5)

    if bgm_path and os.path.exists(bgm_path):
        filter_complex = (
            f"[1:a]volume=1.0,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[voice];"
            f"[2:a]volume={bgm_volume},afade=t=out:st={fade_start:.2f}:d=1.5,"
            f"aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[bgm];"
            f"[voice][bgm]amix=inputs=2:duration=first:dropout_transition=2[aout]"
        )
        return [
            "ffmpeg",
            "-y",
            "-i",
            merged_bg,
            "-i",
            mp3_path,
            "-stream_loop",
            "-1",
            "-i",
            bgm_path,
            "-t",
            f"{duration:.2f}",
            "-vf",
            sub_filter,
            "-filter_complex",
            filter_complex,
            "-map",
            "0:v",
            "-map",
            "[aout]",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "22",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-shortest",
            out_mp4,
        ]

    return [
        "ffmpeg",
        "-y",
        "-i",
        merged_bg,
        "-i",
        mp3_path,
        "-t",
        f"{duration:.2f}",
        "-vf",
        sub_filter,
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "22",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-shortest",
        out_mp4,
    ]


def build_timeline(
    photos: list[tuple[str, int | None]],
    shot_durations: list[float],
    cards: dict[int, str],
    n_beats: int,
    opening_beats: set[int] | None = None,
    no_header_photos: set[str] | None = None,
) -> list[str]:
    """Gán file cho từng shot: shot card giữ card; shot còn lại lấy ảnh của VISUAL ứng với nhịp truyện lúc đó
    (shot rơi vào phần thứ k/n_beats của video -> ảnh từ VISUAL thứ k); không có thì ảnh bài gốc / ảnh bù.
    opening_beats: chỉ số các VISUAL nhắc tới chủ thể trong tiêu đề, dùng cho shot đầu khi VISUAL_1 không có ảnh.
    no_header_photos: ảnh không dùng ở các shot có card tiêu đề (ảnh người thật: card che mặt)."""
    total = sum(shot_durations) or 1.0
    timeline: list[str] = []
    unused = list(range(len(photos)))
    elapsed = 0.0
    reuse = 0
    for j, dur in enumerate(shot_durations):
        mid = elapsed + dur / 2
        elapsed += dur
        if j in cards:
            timeline.append(cards[j])
            continue
        beat = min(int(mid / total * n_beats), n_beats - 1) if n_beats else 0
        usable = [i for i in unused if j >= HEADER_SHOTS or photos[i][0] not in (no_header_photos or set())]
        tagged = [i for i in usable if photos[i][1] is not None]
        untagged = [i for i in usable if photos[i][1] is None]
        near = [i for i in tagged if abs(photos[i][1] - beat) <= 1]
        on_topic = [i for i in tagged if photos[i][1] in (opening_beats or set())]
        pick = None
        # Shot đầu quyết định người xem có lướt qua không: thiếu ảnh VISUAL_1 thì lấy ảnh đúng chủ thể tiêu đề thay vì
        # ảnh cảnh kế bên (video tin Google từng mở bằng ảnh "nhóm người thảo luận" vì VISUAL_1/2 không có ảnh)
        if j == 0 and on_topic and not any(photos[i][1] == 0 for i in tagged):
            pick = min(on_topic, key=lambda i: photos[i][1])
        elif near:
            pick = min(near, key=lambda i: (abs(photos[i][1] - beat), photos[i][1]))
        elif untagged:
            pick = untagged[0]
        elif tagged:
            pick = min(tagged, key=lambda i: (abs(photos[i][1] - beat), photos[i][1]))
        if pick is not None:
            unused.remove(pick)
            timeline.append(photos[pick][0])
            continue
        # Hết ảnh mới: dùng lại theo vòng, tránh trùng shot liền trước
        cand = photos[reuse % len(photos)][0]
        if timeline and cand == timeline[-1] and len(photos) > 1:
            reuse += 1
            cand = photos[reuse % len(photos)][0]
        reuse += 1
        timeline.append(cand)
    return timeline


# Từ không mang nghĩa khi so key fact với câu đọc
_FACT_STOP_WORDS = DANGLING_WORDS | {"they", "them", "it", "will", "now", "just", "says", "said", "you", "can", "has", "have"}


def _content_stems(text: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2 and w not in _FACT_STOP_WORDS}


# Từ chung chung trong tiêu đề, không đủ để coi một cảnh là đúng chủ thể (tin Meta Muse Charm từng mở bằng ảnh
# đồng hồ bấm giờ chỉ vì cảnh đó có chữ "gadget" giống tiêu đề)
_GENERIC_TITLE_STEMS = _content_stems(
    "app apps new device gadget tool tools feature setting user users launch update model chatbot"
)


def _sentences(word_timings: list[tuple[float, float, str]]) -> list[tuple[float, float, str]]:
    """(bắt đầu, kết thúc, nội dung) của từng câu trong lời đọc."""
    spans: list[tuple[float, float, str]] = []
    first = 0
    for i, (_s, _e, word) in enumerate(word_timings):
        if _SENTENCE_END_RE.search(word) or i == len(word_timings) - 1:
            words = word_timings[first:i + 1]
            spans.append((words[0][0], words[-1][1], " ".join(w for _a, _b, w in words)))
            first = i + 1
    return spans


def pick_card_slots(facts: list[str], word_timings: list[tuple[float, float, str]], shot_durations: list[float]) -> list[int]:
    """Đặt mỗi card vào shot trùng câu đang đọc có nhiều từ giống card nhất; tránh 2 shot đầu (hook + tiêu đề)
    và tránh 2 card liền nhau. Không có mốc lời đọc thì đặt ở ~40% và ~75% video."""
    n = len(shot_durations)
    edges = [0.0]
    for d in shot_durations:
        edges.append(edges[-1] + d)
    sentences = _sentences(word_timings)
    fallback = [round(n * 0.4), round(n * 0.75)]
    slots: list[int] = []
    for k, fact in enumerate(facts):
        stems = _content_stems(fact)
        best = max(sentences, key=lambda s: len(stems & _content_stems(s[2])), default=None)
        ranked = [fallback[min(k, 1)]]
        if best is not None and stems & _content_stems(best[2]):
            def overlap(j: int, s0: float = best[0], s1: float = best[1]) -> float:
                return max(0.0, min(edges[j + 1], s1) - max(edges[j], s0))
            ranked = sorted((j for j in range(n) if overlap(j) > 0), key=lambda j: -overlap(j)) + ranked
        ranked += list(range(n))
        slot = next((j for j in ranked if 2 <= j < n and all(abs(j - s) > 1 for s in slots)), None)
        if slot is not None:
            slots.append(slot)
    return slots


def make_fact_cards(
    facts: list[str], slots: list[int], bg_photos: list[str], run_id: str, temp_files: list[str]
) -> dict[int, str]:
    """Tạo ảnh card cho từng key fact, trả về {chỉ số shot: file card}."""
    cards: dict[int, str] = {}
    for k, (fact, slot) in enumerate(zip(facts, slots)):
        fact_path = f"{TMP_DIR}/fact_card_{run_id}_{k}.jpg"
        create_fact_card(fact, fact_path, bg_path=bg_photos[k % len(bg_photos)])
        temp_files.append(fact_path)
        cards[slot] = fact_path
    return cards


# Shot ngắn/dài nhất, và khoảng được phép dời điểm cắt về chỗ ngắt câu
MIN_SHOT_SECONDS = 2.0
MAX_SHOT_SECONDS = 5.0
SNAP_SECONDS = 1.5
_SENTENCE_END_RE = re.compile(r"[.!?][\"'”’)\]]*$")
_CLAUSE_END_RE = re.compile(r"[,;:—–][\"'”’)\]]*$")


def _speech_boundaries(word_timings: list[tuple[float, float, str]]) -> tuple[list[float], list[float]]:
    """Thời điểm ngắt giữa hai từ: sau dấu chấm câu (hết câu) và sau dấu phẩy/chấm phẩy (hết vế)."""
    sentence_ends: list[float] = []
    clause_ends: list[float] = []
    for (_s, end, word), (next_start, _e, _w) in zip(word_timings, word_timings[1:]):
        gap_mid = (end + next_start) / 2
        if _SENTENCE_END_RE.search(word):
            sentence_ends.append(gap_mid)
        elif _CLAUSE_END_RE.search(word):
            clause_ends.append(gap_mid)
    return sentence_ends, clause_ends


def plan_shot_durations(
    n_shots: int, duration: float, sentence_ends: list[float], clause_ends: list[float]
) -> list[float]:
    """Chia đều rồi dời từng điểm cắt về chỗ ngắt câu gần nhất (ưu tiên hết câu), để đổi cảnh khớp lời đọc."""
    edges = [0.0]
    for k in range(1, n_shots):
        ideal = duration * k / n_shots
        lo = edges[-1] + MIN_SHOT_SECONDS
        hi = min(duration - MIN_SHOT_SECONDS * (n_shots - k), edges[-1] + MAX_SHOT_SECONDS)
        cut = ideal
        for candidates in (sentence_ends, clause_ends):
            near = [b for b in candidates if abs(b - ideal) <= SNAP_SECONDS and lo <= b <= hi]
            if near:
                cut = min(near, key=lambda b: abs(b - ideal))
                break
        if lo <= hi:
            cut = min(max(cut, lo), hi)
        edges.append(round(cut * 30) / 30)  # khớp biên frame 30fps
    edges.append(duration)
    return [b - a for a, b in zip(edges, edges[1:])]


def render_timeline(
    timeline: list[str], shot_durations: list[float], card_path: str, run_id: str, temp_files: list[str]
) -> str:
    """Render từng shot rồi nối thành 1 video nền (chưa có tiếng/phụ đề), trả về đường dẫn file."""
    segment_mp4s: list[str] = []
    seen_count: dict[str, int] = {}
    t0 = time.perf_counter()

    for i, (src_path, seg_dur) in enumerate(zip(timeline, shot_durations)):
        seg_out = f"{TMP_DIR}/seg_{run_id}_{i}.mp4"
        repeat_idx = seen_count.get(src_path, 0)
        seen_count[src_path] = repeat_idx + 1
        with Image.open(src_path) as im:
            img_w, img_h = im.size
        layout = "full" if _use_full_frame(img_w, img_h) else "blur-bg"
        repeat_note = f", repeat #{repeat_idx + 1}" if repeat_idx else ""
        print(
            f"[INFO] Shot {i + 1}/{len(timeline)}: {os.path.basename(src_path)} "
            f"{img_w}x{img_h} {layout} {seg_dur:.2f}s{repeat_note}"
        )
        # Khi ảnh lặp lại, nhảy mode chênh hẳn (2 hoặc 3 bước) để đổi hẳn hướng zoom/lia
        mode_val = (i + repeat_idx * 2 + 1) % 5
        render_image_segment(
            src_path,
            seg_dur,
            seg_out,
            mode=mode_val,
            card_png=card_path,
            show_header=(i < HEADER_SHOTS),
        )
        segment_mp4s.append(seg_out)
        temp_files.append(seg_out)

    concat_list = f"{TMP_DIR}/concat_list_{run_id}.txt"
    temp_files.append(concat_list)
    with open(concat_list, "w", encoding="utf-8") as f:
        for seg_file in segment_mp4s:
            f.write(f"file '{seg_file}'\n")

    merged_bg = f"{TMP_DIR}/merged_bg_{run_id}.mp4"
    temp_files.append(merged_bg)
    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_list, "-c", "copy", merged_bg],
        check=True,
    )
    print(f"[INFO] Rendered {len(timeline)} shots in {time.perf_counter() - t0:.1f}s")
    return merged_bg


def build_short_video_hybrid(
    mp3_path: str,
    srt_path: str,
    out_mp4: str,
    article_url: str = "",
    visual_hint: str = "modern laptop code editor",
    visuals: list[str] | None = None,
    story_title: str = "AI Tech Update",
    spoken_script: str = "",
    word_timings: list[tuple[float, float, str]] | None = None,
    key_facts: list[str] | None = None,
    person: str = "",
) -> list[str]:
    """Visual theo từng nhịp chuyện, cắt ~3.8-4.5s/shot, đổi góc rõ khi lặp + phụ đề WordBoundary + BGM nhỏ.
    Trả về các dòng ghi nguồn của ảnh có giấy phép bắt buộc ghi (để thêm vào description)."""
    out_dir = os.path.dirname(out_mp4)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    run_id = _make_run_id()
    duration = get_audio_duration(mp3_path)
    scene_hints = [v.strip() for v in (visuals or []) if v and v.strip()] or [visual_hint]
    story_context = f"{story_title} {' '.join(scene_hints)} {spoken_script}"
    temp_files: list[str] = []

    try:
        card_path = f"{TMP_DIR}/headline_card_{run_id}.png"
        create_headline_card(story_title, card_path)
        temp_files.append(card_path)

        # Nhịp ~3.5 - 4.2s mỗi shot để clip ~35-40s có 9-10 shot chuyển động liên tục
        if duration >= 36:
            target_segments = 10
        elif duration >= 28:
            target_segments = 8
        else:
            target_segments = 7
        facts = [f.strip() for f in (key_facts or []) if f and f.strip()][:2]
        photo_segments = target_segments - len(facts)

        title_stems = _content_stems(story_title) - _GENERIC_TITLE_STEMS
        # Query ngắn "<thương hiệu> logo" cho ảnh mở đầu: query 5 từ của VISUAL_1 hay ra điện thoại chung chung (tin Gemini
        # từng mở bằng ảnh điện thoại cắm trên cát); chỉ dùng khi từ đầu của VISUAL_1 là tên có trong tiêu đề
        first_word = next(iter(re.findall(r"[a-z0-9]+", scene_hints[0].lower())), "")
        opening_query = f"{first_word} logo" if first_word[:5] in title_stems else None
        t0 = time.perf_counter()
        credits: dict[str, str] = {}
        photos = collect_photo_pool(
            article_url,
            scene_hints,
            story_context,
            photo_segments,
            run_id,
            temp_files,
            opening_query=opening_query,
            title_stems=title_stems,
            person=person,
            credits=credits,
        )[:photo_segments]
        print(f"[INFO] Collected {len(photos)}/{photo_segments} photos in {time.perf_counter() - t0:.1f}s")
        if not photos:
            fb_path = f"{TMP_DIR}/fb_0_{run_id}.jpg"
            create_styled_bg_image(fb_path, 0)
            temp_files.append(fb_path)
            photos.append((fb_path, None))

        pool_names = [os.path.basename(p) + ("" if v is None else f"[V{v + 1}]") for p, v in photos]
        print(f"[INFO] Photo pool ({len(photos)}): {pool_names}")

        shot_durations = plan_shot_durations(target_segments, duration, *_speech_boundaries(word_timings or []))
        card_slots = pick_card_slots(facts, word_timings or [], shot_durations)
        cards = make_fact_cards(facts, card_slots, [p for p, _v in photos], run_id, temp_files)
        print(f"[INFO] Key fact cards: {[f'shot {s + 1}: {f}' for s, f in zip(card_slots, facts)]}")

        opening_beats ={k for k, hint in enumerate(scene_hints) if _content_stems(hint) & title_stems}
        timeline = build_timeline(
            photos, shot_durations, cards, n_beats=len(scene_hints), opening_beats=opening_beats,
            no_header_photos=set(credits),
        )
        merged_bg = render_timeline(timeline, shot_durations, card_path, run_id, temp_files)

        bg_dur = get_audio_duration(merged_bg)
        effective_dur = min(duration, bg_dur) if bg_dur > 0 else duration

        if spoken_script.strip() or word_timings:
            ass_path = out_mp4.replace(".mp4", ".ass")
            create_ass_from_script(
                spoken_script,
                effective_dur,
                ass_path,
                words_per_chunk=4,
                word_timings=word_timings,
            )
            temp_files.append(ass_path)
            escaped_ass = ass_path.replace("\\", "/").replace(":", "\\:")
            sub_filter = f"ass='{escaped_ass}'"
        else:
            escaped_srt = srt_path.replace("\\", "/").replace(":", "\\:")
            sub_filter = (
                f"subtitles='{escaped_srt}':force_style="
                "'FontName=DejaVu Sans,FontSize=15,Bold=1,"
                "PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
                "BorderStyle=1,Outline=2,Shadow=1,Alignment=2,MarginV=150'"
            )

        bgm_file = pick_bgm_file("assets/bgm")
        if bgm_file:
            print(f"[INFO] Mixing BGM: {os.path.basename(bgm_file)}")

        mux_cmd = build_ffmpeg_mux_cmd(
            merged_bg=merged_bg,
            mp3_path=mp3_path,
            sub_filter=sub_filter,
            duration=effective_dur,
            out_mp4=out_mp4,
            bgm_path=bgm_file,
            bgm_volume=0.06,
        )
        t0 = time.perf_counter()
        subprocess.run(mux_cmd, check=True)
        print(
            f"[INFO] Video ready: {effective_dur:.1f}s, {os.path.getsize(out_mp4) / (1024 * 1024):.1f} MB, "
            f"subtitles {'ass' if sub_filter.startswith('ass=') else 'srt'}, "
            f"bgm {'on' if bgm_file else 'off'}, mux in {time.perf_counter() - t0:.1f}s"
        )
        # Ảnh trong pool có thể lên shot hoặc làm nền card key fact -> ghi nguồn cho mọi ảnh còn trong pool
        pool_paths = {p for p, _v in photos}
        return [credit for path, credit in credits.items() if path in pool_paths]
    finally:
        for p in temp_files:
            _safe_remove(p)
