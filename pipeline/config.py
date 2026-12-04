import datetime
import os


TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
PIXABAY_API_KEY = os.environ.get("PIXABAY_API_KEY", "").strip()
UNSPLASH_ACCESS_KEY = os.environ.get("UNSPLASH_ACCESS_KEY", "").strip()

# Giọng đang thử nghiệm: nam (Andrew) và nữ (Ava), luân phiên theo ngày để so sánh retention
DEFAULT_TTS_VOICES = ["en-US-AndrewMultilingualNeural", "en-US-AvaMultilingualNeural"]


def _pick_voice(raw: str, day: int) -> str:
    """TTS_VOICE là 1 giọng hoặc danh sách cách nhau dấu phẩy; nhiều giọng thì mỗi ngày (UTC) dùng 1 giọng."""
    voices = [v.strip() for v in raw.split(",") if v.strip()] or DEFAULT_TTS_VOICES
    return voices[day % len(voices)]


TTS_VOICE = _pick_voice(os.environ.get("TTS_VOICE", ""), datetime.datetime.now(datetime.timezone.utc).date().toordinal())
TTS_RATE = os.environ.get("TTS_RATE", "+5%").strip()
TTS_PITCH = os.environ.get("TTS_PITCH", "+0Hz").strip()
RENDER_ALL_STORIES = os.environ.get("RENDER_ALL_STORIES", "false").strip().lower() == "true"
# Số tin Gemini chọn mỗi lần chạy; mỗi tin thêm 2 lượt gọi Gemini (fact-check + kiểm tra ảnh)
STORY_COUNT = int(os.environ.get("STORY_COUNT", "").strip() or 3)
# Từ khóa cách nhau dấu phẩy: bỏ bài có tiêu đề chứa từ đó (tin đã làm video mà vẫn còn trong khung 24h)
SKIP_KEYWORDS = [k.strip().lower() for k in os.environ.get("SKIP_KEYWORDS", "").split(",") if k.strip()]
# Thư mục file tạm: mặc định /tmp (GitHub Actions); đặt env TMP_DIR để chạy thử ở máy khác
TMP_DIR = os.environ.get("TMP_DIR", "/tmp").strip().rstrip("/") or "/tmp"


FRAME_W, FRAME_H = 1080, 1920
# Canvas lớn hơn khung ~8% để lia nhẹ; giữ nhỏ để không phải phóng ảnh quá tay
CANVAS_W, CANVAS_H = 1168, 2076
MAX_ZOOM = 0.04
# Phóng ảnh quá 1.5x sẽ nhòe -> chuyển sang đặt nguyên ảnh giữa nền mờ
MAX_UPSCALE = 1.5
