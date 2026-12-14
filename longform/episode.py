"""Đọc file tập (episode.md).

Cú pháp, mỗi dòng một loại:
    // ghi chú                              bỏ qua
    TITLE: / VOICE: / DESCRIPTION: / VIDEO_FALLBACK: / SOURCE:   thông tin tập (SOURCE lặp được, in vào mô tả)
    BLOCK: pixabay:<mã> | lý do              clip stock không dùng trong tập này (lặp được); clip sai với tập này
                                            có thể đúng với tập khác nên chặn theo tập, không chặn chung
    # Tên chương                            mở chương mới (thành chapter trong mô tả YouTube)
    [loại: a | b | c]                       mở cảnh mới, các dòng chữ sau đó là lời đọc của cảnh
    dòng chữ thường                         lời đọc; mã nguồn [S1] bị bỏ khi đọc và khi làm phụ đề

Loại cảnh và tham số:
    video: từ khóa tìm video stock (Pixabay), hoặc id=<mã video Pixabay> để chọn đúng 1 video
    number: số lớn | mô tả | nguồn
    compare: số 1 | mô tả 1 | số 2 | mô tả 2 | nguồn
    quote: câu trích | người nói | nguồn
    text: dòng chính | dòng phụ | nguồn
    title: tiêu đề | dòng phụ
"""
import re
from dataclasses import dataclass, field

SHOT_ARG_COUNTS = {"video": 1, "number": 3, "compare": 5, "quote": 3, "text": 3, "title": 2}
META_KEYS = ("TITLE", "VOICE", "DESCRIPTION", "VIDEO_FALLBACK")
SOURCE_TAG = re.compile(r"\s*\[S\d+\]")


@dataclass
class Shot:
    kind: str
    args: list[str]
    text: str = ""
    # Tên chương nếu cảnh này mở đầu chương
    chapter: str = ""


@dataclass
class Episode:
    title: str
    voice: str
    description: str = ""
    video_fallback: str = ""
    shots: list[Shot] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    blocked: set[str] = field(default_factory=set)


def parse_episode(path: str) -> Episode:
    meta: dict[str, str] = {}
    shots: list[Shot] = []
    sources: list[str] = []
    blocked: set[str] = set()
    chapter = ""
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    for no, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line or line.startswith("//"):
            continue
        key = re.match(r"^([A-Z_]+):\s*(.*)$", line)
        if key and key.group(1) == "SOURCE":
            sources.append(key.group(2).strip())
        elif key and key.group(1) == "BLOCK":
            blocked.add(key.group(2).split("|", 1)[0].strip())
        elif key and key.group(1) in META_KEYS:
            meta[key.group(1)] = key.group(2).strip()
        elif line.startswith("#"):
            chapter = line.lstrip("#").strip()
        elif shot := re.match(r"^\[(\w+):\s*(.*)\]$", line):
            kind = shot.group(1).lower()
            args = [a.strip() for a in shot.group(2).split("|")]
            if SHOT_ARG_COUNTS.get(kind) != len(args):
                raise ValueError(f"{path}:{no}: shot '{kind}' needs {SHOT_ARG_COUNTS.get(kind, '?')} argument(s), got {len(args)}")
            shots.append(Shot(kind, args, chapter=chapter))
            chapter = ""
        elif not shots:
            raise ValueError(f"{path}:{no}: narration before the first [shot] line")
        else:
            text = SOURCE_TAG.sub("", line).strip()
            shots[-1].text = f"{shots[-1].text} {text}".strip()
    if not meta.get("TITLE") or not meta.get("VOICE"):
        raise ValueError(f"{path}: TITLE and VOICE are required")
    if chapter:
        raise ValueError(f"{path}: chapter '{chapter}' has no shot")
    empty = [i for i, s in enumerate(shots, start=1) if not s.text]
    if empty:
        raise ValueError(f"{path}: shot(s) {empty} have no narration")
    return Episode(
        title=meta["TITLE"],
        voice=meta["VOICE"],
        description=meta.get("DESCRIPTION", ""),
        video_fallback=meta.get("VIDEO_FALLBACK", ""),
        shots=shots,
        sources=sources,
        blocked=blocked,
    )
