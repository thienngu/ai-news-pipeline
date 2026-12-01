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
from pipeline.subtitles import create_ass_from_script
from pipeline.utils import _make_run_id, _safe_remove, get_audio_duration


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


def build_timeline(clean_photos: list[str], n_segments: int) -> list[str]:
    """Xếp ảnh vào n_segments shot."""
    n_photos = len(clean_photos)
    timeline: list[str] = []

    # Tráo thứ tự nhẹ theo từng lượt để tránh lặp y hệt chu kỳ 0-1-2-0-1-2
    order_base = list(range(n_photos))
    for idx_seg in range(n_segments):
        cycle_idx = idx_seg // n_photos
        pos_in_cycle = idx_seg % n_photos
        shifted_idx = (pos_in_cycle + cycle_idx * 2) % n_photos
        cand = clean_photos[order_base[shifted_idx]]
        if timeline and cand == timeline[-1] and n_photos > 1:
            cand = clean_photos[(shifted_idx + 1) % n_photos]
        timeline.append(cand)
    return timeline


def insert_fact_cards(
    timeline: list[str],
    facts: list[str],
    clean_photos: list[str],
    target_segments: int,
    run_id: str,
    temp_files: list[str],
) -> None:
    """Chèn tối đa 2 card chữ key fact: khoảng giữa và gần cuối video."""
    for k, fact in enumerate(facts):
        fact_path = f"{TMP_DIR}/fact_card_{run_id}_{k}.jpg"
        create_fact_card(fact, fact_path, bg_path=clean_photos[k % len(clean_photos)])
        temp_files.append(fact_path)
        pos = round(target_segments * (0.4 if k == 0 else 0.75))
        timeline.insert(min(pos, len(timeline)), fact_path)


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
            show_header=(i < 2),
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
) -> None:
    """Visual theo từng nhịp chuyện, cắt ~3.8-4.5s/shot, đổi góc rõ khi lặp + phụ đề WordBoundary + BGM nhỏ."""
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

        t0 = time.perf_counter()
        clean_photos = collect_photo_pool(
            article_url, scene_hints, story_context, photo_segments, run_id, temp_files
        )[:photo_segments]
        print(f"[INFO] Collected {len(clean_photos)}/{photo_segments} photos in {time.perf_counter() - t0:.1f}s")
        if not clean_photos:
            fb_path = f"{TMP_DIR}/fb_0_{run_id}.jpg"
            create_styled_bg_image(fb_path, 0)
            temp_files.append(fb_path)
            clean_photos.append(fb_path)

        print(f"[INFO] Photo pool ({len(clean_photos)}): {[os.path.basename(x) for x in clean_photos]}")

        timeline = build_timeline(clean_photos, photo_segments)
        insert_fact_cards(timeline, facts, clean_photos, target_segments, run_id, temp_files)
        print(f"[INFO] Key fact cards: {facts}")

        shot_durations = plan_shot_durations(len(timeline), duration, *_speech_boundaries(word_timings or []))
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
    finally:
        for p in temp_files:
            _safe_remove(p)
