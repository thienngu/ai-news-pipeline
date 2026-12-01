import asyncio
import os
import re

import edge_tts

from pipeline.config import TTS_PITCH, TTS_RATE, TTS_VOICE
from topics import topic


def prepare_text_for_tts(text: str) -> str:
    for pattern, repl in topic.TTS_REPLACEMENTS.items():
        text = re.sub(pattern, repl, text)

    text = re.sub(r"\$(\d+(?:\.\d+)?)\s?[Bb]\b", r"\1 billion dollars", text)
    text = re.sub(r"\$(\d+(?:\.\d+)?)\s?[Mm]\b", r"\1 million dollars", text)
    text = re.sub(r"(\d+(?:\.\d+)?)%", r"\1 percent", text)

    text = text.replace(" - ", " — ")
    text = text.replace("...", " — ")
    text = re.sub(r"([.!?])([A-Za-z])", r"\1 \2", text)
    text = re.sub(r"\s{2,}", " ", text).strip()
    return text


async def _synth_mp3_async(
    text: str,
    output_path: str,
    voice: str = TTS_VOICE,
    rate: str = TTS_RATE,
    pitch: str = TTS_PITCH,
) -> list[tuple[float, float, str]]:
    """Tổng hợp giọng nói MP3 và thu thập mốc thời gian từng từ (WordBoundary) để sync phụ đề tuyệt đối."""
    natural_text = prepare_text_for_tts(text)
    communicate = edge_tts.Communicate(
        text=natural_text,
        voice=voice,
        rate=rate,
        pitch=pitch,
    )
    word_timings: list[tuple[float, float, str]] = []
    with open(output_path, "wb") as audio_file:
        async for chunk in communicate.stream():
            ctype = chunk.get("type")
            if ctype == "audio":
                audio_file.write(chunk["data"])
            elif ctype == "WordBoundary":
                start_s = float(chunk.get("offset", 0)) / 10_000_000.0
                dur_s = float(chunk.get("duration", 0)) / 10_000_000.0
                word_txt = str(chunk.get("text", "")).strip()
                if word_txt:
                    word_timings.append((start_s, start_s + max(dur_s, 0.05), word_txt))
    return word_timings


def generate_mp3(text: str, output_path: str, voice: str = TTS_VOICE) -> list[tuple[float, float, str]]:
    parent = os.path.dirname(output_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    return asyncio.run(_synth_mp3_async(text, output_path, voice))
