import base64
import re
import time

import requests

from pipeline.config import GEMINI_API_KEY, STORY_COUNT
from pipeline.script_format import build_script_prompt, clean_telegram_text


GEMINI_MODEL = "gemini-2.5-flash"
GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
# Prompt kèm chữ thân bài + phần "suy nghĩ" của model có thể mất hơn 60s;
# Gemini quá tải (503) thường kéo dài cả phút nên giãn thời gian thử lại (5, 10, 20, 40, 60s)
LLM_TIMEOUT_SECONDS = 150
LLM_MAX_RETRIES = 6
# Giá paid tier (Standard, USD / 1M token) của gemini-3.5-flash-lite: từ 2026-12-01 Google tự chuyển request
# gemini-2.5-flash sang model này và tính theo giá của nó (aistudio.google.com/docs/pricing, xem ngày 2026-12-07).
# gemini-3.8-flash (fact-check): giá tới 2026-12-31, từ 2027-01-01 là $1.50 / $7.50 (xem ngày 2026-12-12).
# Output đã gồm token "suy nghĩ". Dùng free tier thì chi phí thực là 0, con số này là chi phí nếu trả tiền.
MODEL_PRICES = {"gemini-2.5-flash": (0.30, 2.50), "gemini-3.8-flash": (0.75, 3.75)}

# Cộng dồn token và chi phí của các lượt gọi thành công trong 1 lần chạy để tính chi phí/video
usage_totals = {"calls": 0, "input": 0, "output": 0, "cost": 0.0}


def usage_cost_usd() -> float:
    return usage_totals["cost"]


class GeminiQuotaExhausted(RuntimeError):
    """Hết hạn mức theo ngày: thử lại trong lần chạy này chỉ tốn thời gian."""


def _api_error_info(resp: requests.Response) -> tuple[str, float | None, bool]:
    """Đọc lỗi Google trả về: (thông báo + tên hạn mức, số giây Google bảo chờ, có phải hạn mức theo ngày)."""
    try:
        err = resp.json().get("error") or {}
    except ValueError:
        return resp.text[:300], None, False
    details = err.get("details") or []
    quota_ids = [v.get("quotaId", "") for d in details for v in (d.get("violations") or [])]
    retry_delay = next((d.get("retryDelay") for d in details if d.get("retryDelay")), "")
    m = re.match(r"([\d.]+)s$", retry_delay)
    message = (err.get("message") or "").strip()[:300]
    if quota_ids:
        message += f" [quota: {', '.join(quota_ids)}]"
    return message, float(m.group(1)) if m else None, any("PerDay" in q for q in quota_ids)


def generate_text(
    prompt: str,
    max_retries: int = LLM_MAX_RETRIES,
    images: list[bytes] | None = None,
    temperature: float = 0.55,
    model: str = GEMINI_MODEL,
) -> str:
    """Gọi Gemini, trả về text thô; images = ảnh JPEG gửi kèm, đánh nhãn "Image 1", "Image 2"... theo thứ tự.
    temperature: 0 cho việc chấm đúng/sai (kiểm tra ảnh, fact-check) để cùng input cho cùng kết quả giữa các lần chạy.
    model: id model Gemini, mặc định model viết script (fact-check dùng model mạnh hơn).
    Đổi sang AI khác: viết lại hàm này, giữ nguyên input/output."""
    if not GEMINI_API_KEY:
        raise ValueError("Missing GEMINI_API_KEY environment variable.")

    parts: list[dict] = [{"text": prompt}]
    for i, img in enumerate(images or [], start=1):
        parts.append({"text": f"Image {i}:"})
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(img).decode("ascii")}})

    generation_config: dict = {"temperature": temperature, "maxOutputTokens": 8192}
    if model == GEMINI_MODEL:
        # Phần "suy nghĩ" của Gemini 2.5 bị tính chung vào giới hạn output: không giới hạn thì có lúc nó
        # tiêu gần hết token và script bị cắt giữa chừng. 3 story chỉ cần ~1500 token chữ.
        # Model Gemini 3.x khác dùng thinkingLevel thay cho thinkingBudget (aistudio.google.com/docs/thinking):
        # để mức mặc định của model thay vì gửi tham số nó có thể không nhận
        generation_config["thinkingConfig"] = {"thinkingBudget": 1024}
    payload = {"contents": [{"parts": parts}], "generationConfig": generation_config}
    url = GEMINI_ENDPOINT.format(model=model)
    price_in, price_out = MODEL_PRICES.get(model, MODEL_PRICES[GEMINI_MODEL])

    retryable_status = {429, 500, 502, 503, 504}
    last_exc: Exception | None = None

    for attempt in range(1, max_retries + 1):
        retry_after = None
        try:
            resp = requests.post(
                f"{url}?key={GEMINI_API_KEY}",
                json=payload,
                timeout=LLM_TIMEOUT_SECONDS,
            )
            if resp.status_code >= 400:
                reason, retry_after, daily_quota = _api_error_info(resp)
                print(f"[WARN] Gemini HTTP {resp.status_code}: {reason or '(no message)'}")
                if daily_quota:
                    raise GeminiQuotaExhausted(f"Gemini daily quota exhausted: {reason}")
            if resp.status_code in retryable_status:
                raise requests.HTTPError(
                    f"{resp.status_code} Server Error for url: {url}",
                    response=resp,
                )
            resp.raise_for_status()

            data = resp.json()
            candidates = data.get("candidates") or []
            if not candidates:
                raise RuntimeError(f"Gemini returned no candidates: {data}")

            finish = candidates[0].get("finishReason", "?")
            usage = data.get("usageMetadata") or {}
            tokens_in = usage.get("promptTokenCount", 0)
            tokens_out = usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0)
            usage_totals["calls"] += 1
            usage_totals["input"] += tokens_in
            usage_totals["output"] += tokens_out
            usage_totals["cost"] += (tokens_in * price_in + tokens_out * price_out) / 1_000_000
            print(
                f"[INFO] LLM: model={data.get('modelVersion', '?')}, finish={finish}, "
                f"input={usage.get('promptTokenCount', 0)} tokens, "
                f"thinking={usage.get('thoughtsTokenCount', 0)} tokens, "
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
            if retry_after:
                # Hạn mức theo phút: Google báo chính xác cần chờ bao lâu
                sleep_sec = min(retry_after + 1, 90)
            print(f"[WARN] Gemini attempt {attempt}/{max_retries} failed ({exc}). Retrying in {sleep_sec}s...")
            time.sleep(sleep_sec)

    if last_exc:
        raise last_exc
    raise RuntimeError("Unexpected failure in generate_text.")


def generate_scripts_with_gemini(
    articles: list[dict], story_count: int = STORY_COUNT, covered: list[str] | None = None, max_retries: int = LLM_MAX_RETRIES
) -> str:
    prompt = build_script_prompt(articles, story_count, covered)
    return clean_telegram_text(generate_text(prompt, max_retries=max_retries))
