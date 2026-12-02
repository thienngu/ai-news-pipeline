import base64
import time

import anthropic

from pipeline.config import ANTHROPIC_API_KEY
from pipeline.script_format import build_script_prompt, clean_telegram_text


CLAUDE_MODEL = "claude-opus-5-5"
# Opus 5.5 luôn "suy nghĩ" trước khi trả lời; effort quyết định nghĩ nhiều hay ít (mặc định của API là medium)
CLAUDE_EFFORT = "medium"
# Phần suy nghĩ tính chung vào giới hạn output: 3 story chỉ cần ~1500 token chữ, còn lại để dành cho suy nghĩ
LLM_MAX_TOKENS = 16000
LLM_TIMEOUT_SECONDS = 300
# SDK tự thử lại khi lỗi mạng, 429, 5xx (giãn dần thời gian chờ, theo retry-after nếu server báo)
LLM_MAX_RETRIES = 6
# Lỗi báo giữa chừng khi đang stream (vd. overloaded) thì SDK không tự thử lại
LLM_STREAM_RETRIES = 2
LLM_STREAM_RETRY_DELAY_SECONDS = 15


def generate_text(prompt: str, max_retries: int = LLM_MAX_RETRIES, images: list[bytes] | None = None) -> str:
    """Gọi Claude, trả về text thô; images = ảnh JPEG gửi kèm, đánh nhãn "Image 1", "Image 2"... theo thứ tự.
    Đổi sang AI khác: viết lại hàm này, giữ nguyên input/output."""
    if not ANTHROPIC_API_KEY:
        raise ValueError("Missing ANTHROPIC_API_KEY environment variable.")

    content: list[dict] = [{"type": "text", "text": prompt}]
    for i, img in enumerate(images or [], start=1):
        content.append({"type": "text", "text": f"Image {i}:"})
        content.append({
            "type": "image",
            "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.standard_b64encode(img).decode("ascii")},
        })

    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY, timeout=LLM_TIMEOUT_SECONDS, max_retries=max_retries)
    # Stream thay vì chờ cả câu trả lời: chờ lâu dễ quá timeout rồi SDK gửi lại từ đầu (tốn thêm 1 lượt tiền).
    # Bộ lọc an toàn của Claude có thể chặn nhầm tin về hack/an ninh mạng -> fallbacks="default" để Anthropic
    # tự chạy lại bằng model khác thay vì trả về lời từ chối; bị chặn giữa chừng thì model khác viết tiếp trên cùng stream
    for attempt in range(LLM_STREAM_RETRIES + 1):
        try:
            with client.beta.messages.stream(
                model=CLAUDE_MODEL,
                max_tokens=LLM_MAX_TOKENS,
                output_config={"effort": CLAUDE_EFFORT},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                messages=[{"role": "user", "content": content}],
            ) as stream:
                resp = stream.get_final_message()
            break
        except anthropic.APIStatusError as exc:
            # Lỗi trước khi stream mở (HTTP 4xx/5xx) SDK đã tự thử lại; chỉ thử lại lỗi báo trong stream (HTTP 200)
            if exc.status_code >= 400 or attempt == LLM_STREAM_RETRIES:
                raise
            print(f"[WARN] LLM stream error ({exc.message}); retrying in {LLM_STREAM_RETRY_DELAY_SECONDS}s")
            time.sleep(LLM_STREAM_RETRY_DELAY_SECONDS)
    print(
        f"[INFO] LLM: stop={resp.stop_reason}, model={resp.model}, input={resp.usage.input_tokens} tokens, "
        f"output={resp.usage.output_tokens} tokens (incl. thinking)"
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError(f"Claude declined the request: {resp.stop_details}")
    if resp.stop_reason == "max_tokens":
        print("[WARN] LLM output hit the token limit; incomplete stories will be skipped")

    # Model dự phòng viết tiếp ngay sau phần đã viết (giữa block "fallback") nên nối liền, không chèn xuống dòng
    text = "".join(b.text for b in resp.content if b.type == "text").strip()
    if not text:
        raise RuntimeError("Claude returned empty text.")
    return text


def generate_scripts_with_gemini(articles: list[dict], max_retries: int = LLM_MAX_RETRIES) -> str:
    return clean_telegram_text(generate_text(build_script_prompt(articles), max_retries=max_retries))
