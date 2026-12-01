import os


TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
PIXABAY_API_KEY = os.environ.get("PIXABAY_API_KEY", "").strip()
UNSPLASH_ACCESS_KEY = os.environ.get("UNSPLASH_ACCESS_KEY", "").strip()

TTS_VOICE = os.environ.get("TTS_VOICE", "en-US-GuyNeural").strip()
TTS_RATE = os.environ.get("TTS_RATE", "+5%").strip()
TTS_PITCH = os.environ.get("TTS_PITCH", "+0Hz").strip()
RENDER_ALL_STORIES = os.environ.get("RENDER_ALL_STORIES", "false").strip().lower() == "true"
# Thư mục file tạm: mặc định /tmp (GitHub Actions); đặt env TMP_DIR để chạy thử ở máy khác
TMP_DIR = os.environ.get("TMP_DIR", "/tmp").strip().rstrip("/") or "/tmp"


FRAME_W, FRAME_H = 1080, 1920
# Canvas lớn hơn khung ~8% để lia nhẹ; giữ nhỏ để không phải phóng ảnh quá tay
CANVAS_W, CANVAS_H = 1168, 2076
MAX_ZOOM = 0.04
# Phóng ảnh quá 1.5x sẽ nhòe -> chuyển sang đặt nguyên ảnh giữa nền mờ
MAX_UPSCALE = 1.5
