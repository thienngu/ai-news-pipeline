import io
import os
import re
import time

from PIL import Image

from pipeline.llm import generate_text

PHOTO_CHECK_PROMPT = """
You are the photo editor for a vertical news video. Decide for each stock photo whether it can appear in this story's video.

DROP a photo only when it is clearly wrong for this story:
- It is about something else entirely (a pregnancy test for "SAT test results", an icy branch for "a footnote in a PhD thesis").
- It could embarrass or upset viewers next to this story: medical, sexual, weapons, violence, death, or protests and politics the story does not mention.
- Its main subject is a specific brand, app screen, product, building, landmark or famous person the story does not mention (a Microsoft Teams window, an Alipay payment code, a soda can label, the Eiffel Tower), so viewers would think they are involved. Small logos on everyday laptops and phones, like the Apple logo, are fine.
- Its main subject is the face of a real person (an official portrait of a politician, a person speaking at a podium or microphone) when the story is about named people such as lawmakers, executives or officials, unless you can clearly tell it is one of the people the story names, because viewers would take that person for someone in the story (Jimmy Carter's portrait for a story about Senator John Kennedy).
- It shows national flags, a parliament or legislative chamber, a government building or other national symbols of a different country than the one in the story (the Canadian or Australian Senate chamber for a US Senate hearing, the US Capitol dome or rotunda for a lawsuit or event in Canada), because viewers would take it for the real place.
- It shows a government building other than the one the story is about, even in the same country (a red-stone state capitol dome for a story about the US Congress, whose Capitol in Washington is white; any state capitol for a company's SEC filing), because viewers would take it for the real place.
- It shows readable text in a language other than English (a typed page in Turkish, a Chinese sign), unless the story is about that country or language, because viewers would take it for a document or place in the story.
- It shows a readable screen of an app or website that is not the story's product, even one you do not recognize (an eSIM shop, a photo editor, a news widget), when the story is about a specific app or service, because viewers would take that screen for the story's app.
- It shows a table, chart or dashboard of real figures the story does not report (COVID case counts, stock prices, election results), so viewers would read them as this story's data.
- It is mostly text, a word collage or an abstract pattern with no clear subject.
- It shows a different kind of device than the one the story is about, or a recognizable device from another company when the story is about one company's device, so it contradicts what viewers hear (an analog watch for a smartwatch app, a flip phone or landline for a smartphone feature, an Apple Watch for a Meta gadget).
- It is marked (opening frame) and does not clearly show the story's main company, product or device (a game screen, an unrelated app or a generic office for a story about a specific product). The opening frame decides whether viewers keep watching, so be strict here only.
KEEP everything else: photos that fit their scene, photos that only loosely match their scene but still suit the story, and generic scenes that suit the story's subject (for a tech story: laptops, phones, code on screens, offices). When unsure, KEEP.

STORY
{story}

IMAGES (the scene each image was found for)
{scenes}

Answer with one line per image, then one OPENING line, and nothing else:
<number>: KEEP
<number>: DROP - <short reason>
OPENING: <number> - <the logo, app or product name you can actually see in that image>
for the kept image, from any scene and not only those marked (opening frame), in which viewers would instantly recognize the story's main company, product or device, to use as the first frame they see (a large, clearly visible logo, app or device beats a small or partly hidden one; a phone, laptop or screen whose brand you cannot see does not count); OPENING: NONE if no kept image does
""".strip()


# Đủ lớn để Gemini đọc được chữ trong ảnh (bảng số liệu, màn hình app); ở 512px video từng lọt ảnh bảng số ca COVID
def _thumbnail_jpeg(path: str, max_side: int = 768) -> bytes:
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=80)
    return buf.getvalue()


def drop_unrelated_photos(
    photos: list[tuple[str, int | None]],
    scene_hints: list[str],
    story_context: str,
    title_stems: set[str] | None = None,
) -> list[tuple[str, int | None]]:
    """Gemini xem ảnh stock và loại ảnh lạc đề / dễ gây hiểu lầm mà bộ lọc theo tag không thấy được.
    Ảnh Gemini chọn làm khung hình đầu được đưa lên đầu danh sách và gắn nhãn VISUAL_1 để build_timeline dùng cho shot đầu;
    có title_stems thì chỉ nhận khi thứ Gemini nói thấy trong ảnh có tên chủ thể của tiêu đề.
    Lỗi gọi Gemini thì giữ nguyên ảnh để vẫn ra video."""
    if not photos:
        return photos
    scenes = "\n".join(
        f"{i}: {scene_hints[v] if v is not None and v < len(scene_hints) else 'general filler'}"
        f"{' (opening frame)' if v == 0 else ''}"
        for i, (_p, v) in enumerate(photos, start=1)
    )
    t0 = time.perf_counter()
    try:
        reply = generate_text(
            PHOTO_CHECK_PROMPT.format(story=story_context, scenes=scenes),
            images=[_thumbnail_jpeg(p) for p, _v in photos],
            temperature=0,
        )
    except Exception as exc:
        print(f"[WARN] Photo check failed ({type(exc).__name__}: {exc}); keeping all {len(photos)} photos")
        return photos

    verdicts = {
        int(m.group(1)): (m.group(2).upper(), m.group(3).strip())
        for m in re.finditer(
            r"^[^\w\n]*(?:image[ \t]*)?(\d+)[^\w\n]+(KEEP|DROP)\b[^\w\n]*(.*)$", reply, flags=re.MULTILINE | re.IGNORECASE
        )
    }
    # Ảnh Gemini bỏ sót là ảnh chưa được xem nên loại (video từng mở bằng logo Porsche ở lần có 1 ảnh không có nhận xét);
    # không đọc được dòng nào thì giữ hết như khi gọi lỗi để vẫn ra video
    default = ("DROP", "no verdict") if verdicts else ("KEEP", "")
    kept, dropped = [], []
    for i, (p, v) in enumerate(photos, start=1):
        verdict, reason = verdicts.get(i, default)
        if verdict == "DROP":
            tag = "" if v is None else f"[V{v + 1}]"
            dropped.append(f"{os.path.basename(p)}{tag}: {reason or 'no reason given'}")
        else:
            kept.append((p, v))
    missing = sum(1 for i in range(1, len(photos) + 1) if i not in verdicts)
    print(
        f"[INFO] Photo check: kept {len(kept)}/{len(photos)} stock photos in {time.perf_counter() - t0:.1f}s"
        + (f" ({missing} without a verdict, {'dropped' if verdicts else 'kept'})" if missing else "")
    )
    for line in dropped:
        print(f"[INFO]   - dropped {line}")

    # Đoán ảnh mở đầu theo chữ của cảnh từng để lọt ảnh điện thoại cắm trên cát cho tin Google; Gemini nhìn ảnh chọn chắc hơn
    # nhưng chỉ chọn thôi thì vẫn có lúc chọn đúng ảnh đó, nên bắt nó nói thấy logo/tên gì rồi đối chiếu với tiêu đề
    opening = re.search(r"^[^\w\n]*OPENING[^\w\n]*(\d+)[^\w\n]*(.*)$", reply, flags=re.MULTILINE | re.IGNORECASE)
    pick = int(opening.group(1)) if opening else 0
    if 1 <= pick <= len(photos) and verdicts.get(pick, default)[0] == "KEEP":
        path, v = photos[pick - 1]
        name = f"{os.path.basename(path)}{'' if v is None else f'[V{v + 1}]'}"
        evidence = opening.group(2).strip()
        if title_stems and not {w[:5] for w in re.findall(r"[a-z0-9]+", evidence.lower())} & title_stems:
            # Thứ Gemini đọc được trong ảnh không phải chủ thể của tin: loại luôn, không thì shot đầu vẫn có thể lấy ảnh này
            # khi thiếu ảnh VISUAL_1 (tin Nvidia từng mở bằng laptop có chữ SAMSUNG)
            kept = [(p, w) for p, w in kept if p != path]
            print(f"[INFO]   - opening frame {name} rejected and dropped: {evidence or 'no reason given'}")
        else:
            kept = [(path, 0)] + [(p, w) for p, w in kept if p != path]
            print(f"[INFO]   - opening frame: {name} ({evidence or 'no reason given'})")
    return kept
