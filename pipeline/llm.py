import base64
import time

import requests

from pipeline.config import GEMINI_API_KEY
from pipeline.script_format import build_script_prompt, clean_telegram_text


GEMINI_ENDPOINT = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    "gemini-2.5-flash:generateContent"
)
# Prompt kèm chữ thân bài + phần "suy nghĩ" của model có thể mất hơn 60s;
# Gemini quá tải (503) thường kéo dài cả phút nên giãn thời gian thử lại (5, 10, 20, 40, 60s)
LLM_TIMEOUT_SECONDS = 150
LLM_MAX_RETRIES = 6


def generate_text(prompt: str, max_retries: int = LLM_MAX_RETRIES, images: list[bytes] | None = None) -> str:
    """Gọi Gemini, trả về text thô; images = ảnh JPEG gửi kèm, đánh nhãn "Image 1", "Image 2"... theo thứ tự.
    Đổi sang AI khác: viết lại hàm này, giữ nguyên input/output."""
    if not GEMINI_API_KEY:
        raise ValueError("Missing GEMINI_API_KEY environment variable.")

    parts: list[dict] = [{"text": prompt}]
    for i, img in enumerate(images or [], start=1):
        parts.append({"text": f"Image {i}:"})
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(img).decode("ascii")}})

    payload = {
        "contents": [{"parts": parts}],
        # Phần "suy nghĩ" của Gemini 2.5 bị tính chung vào giới hạn output: không giới hạn thì có lúc nó
        # tiêu gần hết token và script bị cắt giữa chừng. 3 story chỉ cần ~1500 token chữ.
        "generationConfig": {
            "temperature": 0.55,
            "maxOutputTokens": 8192,
            "thinkingConfig": {"thinkingBudget": 1024},
        },
    }

    retryable_status = {429, 500, 502, 503, 504}
    last_exc: Exception | None = None

    for attempt in range(1, max_retries + 1):
        try:
            resp = requests.post(
                f"{GEMINI_ENDPOINT}?key={GEMINI_API_KEY}",
                json=payload,
                timeout=LLM_TIMEOUT_SECONDS,
            )
            if resp.status_code in retryable_status:
                raise requests.HTTPError(
                    f"{resp.status_code} Server Error for url: {GEMINI_ENDPOINT}",
                    response=resp,
                )
            resp.raise_for_status()

            data = resp.json()
            candidates = data.get("candidates") or []
            if not candidates:
                raise RuntimeError(f"Gemini returned no candidates: {data}")

            finish = candidates[0].get("finishReason", "?")
            usage = data.get("usageMetadata") or {}
            print(
                f"[INFO] LLM: finish={finish}, thinking={usage.get('thoughtsTokenCount', 0)} tokens, "
                f"output={usage.get('candidatesTokenCount', 0)} tokens"
            )
            if finish == "MAX_TOKENS":
                print("[WARN] LLM output hit the token limit; incomplete stories will be skipped")

            parts = candidates[0].get("content", {}).get("parts", [])
            text = "\n".join(p.get("text", "") for p in parts if p.get("text")).strip()
            if not text:
                raise RuntimeError("Gemini returned empty text.")
            return text

        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError, requests.HTTPError) as exc:
            last_exc = exc
            is_retryable = isinstance(exc, (requests.exceptions.Timeout, requests.exceptions.ConnectionError))
            if isinstance(exc, requests.HTTPError) and exc.response is not None:
                is_retryable = exc.response.status_code in retryable_status

            if not is_retryable or attempt == max_retries:
                raise

            sleep_sec = min(60, 5 * 2 ** (attempt - 1))
            print(f"[WARN] Gemini attempt {attempt}/{max_retries} failed ({exc}). Retrying in {sleep_sec}s...")
            time.sleep(sleep_sec)

    if last_exc:
        raise last_exc
    raise RuntimeError("Unexpected failure in generate_text.")


def generate_scripts_with_gemini(articles: list[dict], max_retries: int = LLM_MAX_RETRIES) -> str:
    return clean_telegram_text(generate_text(build_script_prompt(articles), max_retries=max_retries))
