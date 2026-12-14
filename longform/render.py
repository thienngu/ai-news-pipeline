import math
import os
import re
import subprocess

from longform.cards import H, W, render_card
from longform.clip_check import drop_unfit_clips
from longform.episode import Episode
from longform.stock_video import download_clip, search_clips
from pipeline.subtitles import _format_ass_time, _sanitize_ass_token
from pipeline.tts import generate_mp3

FPS = 30
# Mỗi file giọng đã có 0.4s lặng ở đầu (pipeline.tts); thêm chút lặng cuối để chuyển cảnh không cắt ngang câu
TAIL_SECONDS = 0.15
# Clip stock chiếu tối đa 6s rồi đổi clip; bỏ 0.5s đầu vì nhiều clip mở bằng khung mờ/fade
CLIP_MAX_SECONDS = 6.0
CLIP_SKIP_SECONDS = 0.5
MAX_CLIPS_PER_SHOT = 6
# Số clip đầu của mỗi query gửi Gemini duyệt (1 lượt gọi/cảnh); cảnh dài nhất tập 1 cần 3 clip
CHECK_CANDIDATES = 8
# Mọi đoạn mã hóa cùng thông số để ghép bằng concat mà không lệch khung
SEGMENT_X264 = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(FPS)]
SUB_MAX_WORDS = 7


def _ffmpeg(args: list[str], cwd: str | None = None) -> None:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True, cwd=cwd)


def _duration(path: str) -> float:
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", path],
        text=True,
    )
    return float(out.strip())


def _to_frames(seconds: float) -> float:
    """Làm tròn lên số khung hình để tổng thời lượng video và giọng khớp nhau sau khi ghép."""
    return math.ceil(seconds * FPS) / FPS


def _render_still(png: str, dur: float, out: str) -> None:
    _ffmpeg(["-loop", "1", "-framerate", str(FPS), "-i", png, "-t", f"{dur:.3f}", *SEGMENT_X264, out])


def _render_clips(clips: list[tuple[str, float]], dur: float, out: str) -> None:
    """Nối các clip (đường dẫn, độ dài) cho đủ dur giây; thiếu thì lặp clip cuối."""
    inputs: list[str] = []
    remaining = dur
    for k, (path, clip_dur) in enumerate(clips):
        piece = min(clip_dur - CLIP_SKIP_SECONDS, CLIP_MAX_SECONDS, remaining)
        if k == len(clips) - 1 and piece < remaining:
            inputs += ["-stream_loop", "-1", "-t", f"{remaining:.3f}", "-i", path]
            remaining = 0.0
        else:
            inputs += ["-ss", f"{CLIP_SKIP_SECONDS}", "-t", f"{piece:.3f}", "-i", path]
            remaining -= piece
        if remaining <= 0:
            break
    n = inputs.count("-i")
    scale = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps={FPS},format=yuv420p"
    graph = ";".join(f"[{k}:v]{scale}[v{k}]" for k in range(n)) + ";" + "".join(f"[v{k}]" for k in range(n))
    graph += f"concat=n={n}:v=1:a=0[out]"
    _ffmpeg([*inputs, "-filter_complex", graph, "-map", "[out]", "-t", f"{dur:.3f}", "-an", *SEGMENT_X264, out])


def _fetch_clips(
    queries: list[str], need: float, work_dir: str, shot_no: int, narration: str, topic: str, blocked: set[str]
) -> tuple[list[tuple[str, float]], list[dict]]:
    """Tải clip theo query đầu tiên có kết quả cho tới khi đủ thời lượng; trả về (clip, thông tin clip để ghi log)."""
    for query in [q for q in queries if q]:
        files: list[tuple[str, float]] = []
        used: list[dict] = []
        total = 0.0
        candidates = search_clips(query, blocked)
        # Clip chọn đích danh bằng id= thì đã xem tận mắt, không cần Gemini duyệt
        if not query.startswith("id="):
            print(f"[INFO] Shot {shot_no}: checking {min(len(candidates), CHECK_CANDIDATES)} clip(s) for {query!r}")
            candidates = drop_unfit_clips(candidates[:CHECK_CANDIDATES], narration, topic)
        for clip in candidates:
            if total >= need or len(files) >= MAX_CLIPS_PER_SHOT:
                break
            path = f"{work_dir}/clip_{shot_no:02d}_{len(files)}.mp4"
            if not download_clip(clip, path):
                continue
            clip_dur = _duration(path)
            if clip_dur <= CLIP_SKIP_SECONDS + 1.0:
                continue
            files.append((path, clip_dur))
            used.append({**clip, "query": query})
            total += min(clip_dur - CLIP_SKIP_SECONDS, CLIP_MAX_SECONDS)
        if files:
            return files, used
        print(f"[WARN] Shot {shot_no}: no usable Pixabay clip for {query!r}")
    return [], []


def _subtitle_chunks(words: list[tuple[float, float, str]], shot_end: float) -> list[tuple[float, float, str]]:
    """Cụm phụ đề tối đa SUB_MAX_WORDS từ, ngắt sau dấu chấm câu; không vắt qua cảnh sau."""
    groups: list[list[tuple[float, float, str]]] = [[]]
    for w in words:
        cur = groups[-1]
        if cur and (len(cur) >= SUB_MAX_WORDS or re.search(r"[.!?]$", cur[-1][2]) or (len(cur) >= 4 and re.search(r"[,;:]$", cur[-1][2]))):
            groups.append([])
        groups[-1].append(w)
    chunks = []
    for gi, g in enumerate(groups):
        if not g:
            continue
        next_start = groups[gi + 1][0][0] if gi + 1 < len(groups) else shot_end
        chunks.append((g[0][0], min(g[-1][1] + 0.3, next_start), " ".join(_sanitize_ass_token(w[2]) for w in g)))
    return chunks


def _write_ass(chunks: list[tuple[float, float, str]], path: str) -> None:
    header = (
        f"[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,DejaVu Sans,52,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,"
        "-1,0,0,0,100,100,0,0,1,3,1,2,200,200,48,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events = [f"Dialogue: 0,{_format_ass_time(s)},{_format_ass_time(e)},Default,,0,0,0,,{text}" for s, e, text in chunks]
    with open(path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(events) + "\n")


def render_episode(ep: Episode, work_dir: str, out_mp4: str) -> tuple[list[tuple[float, str]], list[str], float]:
    """Dựng cả tập thành out_mp4; trả về (chapter (giây bắt đầu, tên), log clip stock đã dùng, tổng thời lượng)."""
    chapters: list[tuple[float, str]] = []
    clip_log: list[str] = []
    sub_chunks: list[tuple[float, float, str]] = []
    seg_list, wav_list = [], []
    t = 0.0
    for i, shot in enumerate(ep.shots, start=1):
        mp3 = f"{work_dir}/shot_{i:02d}.mp3"
        timings, voice = generate_mp3(shot.text, mp3, voice=ep.voice)
        # generate_mp3 đổi sang giọng dự phòng ở lần thử cuối; video dài đổi giọng giữa chừng thì phải dựng lại
        if voice != ep.voice:
            raise RuntimeError(f"Shot {i}: TTS fell back to {voice}; rerun the workflow")
        dur = _to_frames(_duration(mp3) + TAIL_SECONDS)
        wav = f"shot_{i:02d}.wav"
        _ffmpeg(["-i", mp3, "-af", f"apad=whole_dur={dur:.3f}", "-t", f"{dur:.3f}", "-ar", "48000", "-ac", "2", wav], cwd=work_dir)

        seg = f"seg_{i:02d}.mp4"
        clips: list[tuple[str, float]] = []
        if shot.kind == "video":
            clips, used = _fetch_clips([shot.args[0], ep.video_fallback], dur, work_dir, i, shot.text, ep.title, ep.blocked)
            clip_log += [f"shot {i} ({c['query']}): {c['key']} {c['page']}" for c in used]
        if clips:
            _render_clips(clips, dur, f"{work_dir}/{seg}")
        else:
            # Cảnh thẻ, hoặc cảnh video không tìm được clip nào: dùng thẻ tiêu đề chương thay cho màn hình trống
            kind, args = (shot.kind, shot.args) if shot.kind != "video" else ("title", [shot.chapter or ep.title, ""])
            png = f"{work_dir}/card_{i:02d}.png"
            render_card(kind, args, png)
            _render_still(png, dur, f"{work_dir}/{seg}")

        if shot.chapter:
            chapters.append((t, shot.chapter))
        sub_chunks += _subtitle_chunks([(t + s, t + e, w) for s, e, w in timings], t + dur)
        seg_list.append(seg)
        wav_list.append(wav)
        print(f"[INFO] Shot {i}/{len(ep.shots)} ({shot.kind}): {dur:.1f}s, total {t + dur:.1f}s")
        t += dur

    with open(f"{work_dir}/segments.txt", "w", encoding="utf-8") as f:
        f.writelines(f"file '{s}'\n" for s in seg_list)
    with open(f"{work_dir}/voice.txt", "w", encoding="utf-8") as f:
        f.writelines(f"file '{w}'\n" for w in wav_list)
    _ffmpeg(["-f", "concat", "-safe", "0", "-i", "voice.txt", "-c", "copy", "voice.wav"], cwd=work_dir)
    _write_ass(sub_chunks, f"{work_dir}/subs.ass")
    # Chạy trong work_dir để filter ass đọc tên file tương đối, khỏi phải escape đường dẫn
    _ffmpeg(
        [
            "-f", "concat", "-safe", "0", "-i", "segments.txt", "-i", "voice.wav",
            "-vf", "ass=subs.ass", "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", "-shortest", out_mp4,
        ],
        cwd=work_dir,
    )
    return chapters, clip_log, t
