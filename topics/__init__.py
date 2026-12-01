"""Chọn chủ đề video qua env TOPIC = tên file trong thư mục topics/ (mặc định: ai_news)."""
import importlib
import os

TOPIC_NAME = os.environ.get("TOPIC", "ai_news").strip() or "ai_news"
topic = importlib.import_module(f"{__name__}.{TOPIC_NAME}")
