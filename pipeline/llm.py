import time

import requests

from pipeline.config import GEMINI_API_KEY
from pipeline.script_format import build_script_prompt, clean_telegram_text


GEMINI_ENDPOINT = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    "gemini-2.5-flash:generateContent"
)


def generate_text(prompt: str, max_retries: int = 4) -> str:
    """Gọi Gemini, trả về text thô. Đổi sang AI khác: viết lại hàm này, giữ nguyên input/output."""
    if not GEMINI_API_KEY:
        raise ValueError("Missing GEMINI_API_KEY environment variable.")

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.55,
            "maxOutputTokens": 4096,
        },
    }

    retryable_status = {429, 500, 502, 503, 504}
    last_exc: Exception | None = None

    for attempt in range(1, max_retries + 1):
        try:
            resp = requests.post(
                f"{GEMINI_ENDPOINT}?key={GEMINI_API_KEY}",
                json=payload,
                timeout=60,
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

            sleep_sec = 2 ** attempt
            print(f"[WARN] Gemini attempt {attempt}/{max_retries} failed ({exc}). Retrying in {sleep_sec}s...")
            time.sleep(sleep_sec)

    if last_exc:
        raise last_exc
    raise RuntimeError("Unexpected failure in generate_text.")


def generate_scripts_with_gemini(articles: list[dict], max_retries: int = 4) -> str:
    return clean_telegram_text(generate_text(build_script_prompt(articles), max_retries=max_retries))
