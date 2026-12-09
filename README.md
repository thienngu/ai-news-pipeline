# ai-news-pipeline

Bot tự động: lấy tin → LLM (Gemini) viết script → giọng đọc + phụ đề → chọn ảnh → render video dọc 9:16 → gửi Telegram.
Chạy hằng ngày bằng GitHub Actions ([.github/workflows/daily.yml](.github/workflows/daily.yml)), lệnh `python bot.py`.

## Cấu trúc

```
bot.py                      entrypoint, chỉ gọi pipeline.main.main()
topics/
  __init__.py               chọn chủ đề theo env TOPIC (mặc định ai_news)
  ai_news.py                mọi thứ riêng của chủ đề tin AI
pipeline/
  main.py                   luồng chính
  check_news.py             chỉ lấy tin rồi gửi danh sách lên Telegram, không gọi Gemini
                            (workflow check-news.yml: xem có tin mới không trước khi chạy daily.yml)
  config.py                 secrets/env, thông số khung hình
  sources.py                lấy tin RSS (+ chữ thân bài gửi kèm cho LLM)
  article_text.py           lấy chữ thân bài để LLM viết đúng nội dung bài, không chỉ dựa vào tóm tắt RSS 
  llm.py                    gọi Gemini
  script_format.py          ghép prompt + parse output (STORY/TITLE/SCRIPT/VISUAL/KEY_FACT/SOURCE)
  fact_check.py             LLM đọc lại từng story so với bài gốc, sửa chỗ nói sai/nói quá
  publish_gate.py           cổng tự đăng (dòng Auto-publish trong caption Telegram): REJECT = không upload (fact-check không
                            chạy được, con số bài gốc không có, video_check thấy khung hình sai), HOLD = upload private chờ
                            duyệt tay (tin tội phạm / kiện tụng / đời tư, hoặc cổng không chấm được), PASS = được tự đăng
  video_check.py            xem lại video thành phẩm: độ phân giải, có tiếng, và Gemini xem khung hình cách 3 giây
                            (logo hãng khác, mặt người lạ, chữ bị che); lọc ảnh trước khi ghép vẫn giữ vì nó thay được ảnh
  tts.py                    giọng đọc edge-tts
  subtitles.py              phụ đề ASS/SRT
  layout.py                 quyết định ảnh phủ kín khung hay đặt trên nền mờ
  images/                   article.py (ảnh bài gốc), stock.py (Unsplash/Pixabay), commons.py (ảnh người thật trong tin
                            từ Wikimedia Commons, chỉ CC0/public domain/CC BY, ghi nguồn vào description), filters.py, pool.py,
                            relevance.py (Gemini xem ảnh stock, loại ảnh lạc đề / dễ gây hiểu lầm)
  render/                   cards.py (header, card chữ), segment.py (1 shot pan/zoom), video.py (ghép video)
  publish.py                gửi Telegram, upload YouTube (private) và hẹn giờ đăng
  schedule_youtube.py       hẹn giờ đăng các video đã review (workflow schedule-youtube.yml)
  youtube_auth.py           chạy 1 lần trên máy cá nhân để lấy refresh token YouTube
```

## Đăng YouTube

1. `daily.yml` upload từng video lên YouTube ở chế độ **private** (có tiêu đề, mô tả, tag), mã video nằm ở dòng `YouTube (private)` trong caption Telegram. Video bị cổng tự đăng REJECT thì không upload.
2. Review video. Dòng `Auto-publish: PASS / HOLD (lý do) / REJECT (lý do)` trong caption là kết quả cổng tự đăng; hiện chỉ để so với kết quả review, chưa tự hẹn giờ.
3. Chạy `schedule-youtube.yml` với mã các video đạt, theo thứ tự muốn đăng: video đầu đăng sau `first_in_minutes` phút, các video sau cách nhau `gap_hours` giờ. Video không đạt để nguyên private (xóa trong Studio nếu muốn). Comment ghim vẫn đăng tay (API không có chức năng ghim, video private không cho comment); nội dung comment là tin Telegram riêng ngay dưới video, chạm vào là copy.

Setup 1 lần: tạo Google Cloud project, bật YouTube Data API v3, tạo OAuth consent screen (External, chuyển sang **In production**: để Testing thì refresh token hết hạn sau 7 ngày) và OAuth client loại Desktop app, tải file JSON, chạy `python -m pipeline.youtube_auth <file.json>`, đặt 3 secret nó in ra vào GitHub.

## Muốn thay đổi thì sửa ở đâu

| Muốn | Sửa ở đâu |
|---|---|
| Đổi chủ đề | Copy `topics/ai_news.py` thành `topics/<ten>.py`, sửa nội dung, đặt env `TOPIC=<ten>` trong workflow |
| Đổi / thêm nguồn RSS | `RSS_FEEDS` trong file topic |
| Nguồn không phải RSS (API...) | Thêm hàm trong `pipeline/sources.py`, gọi trong `pipeline/main.py` |
| Đổi giọng văn, cách chọn tin | `SCRIPT_BRIEF` trong file topic |
| Thêm / sửa cảnh ảnh stock | `SCENE_CATALOG` (tên cảnh -> query ảnh cố định) trong file topic; ảnh xấu đã gặp thì thêm mã vào `BLOCKED_STOCK_PHOTOS` |
| Nguồn được lấy ảnh bài gốc | `ARTICLE_IMAGE_DOMAINS` trong file topic (chỉ nguồn tự làm ảnh, tránh ảnh agency có bản quyền) |
| Đổi AI viết script | `generate_text()` trong `pipeline/llm.py` (input prompt + ảnh JPEG tùy chọn, output text) |
| Đổi format output của AI | `SCRIPT_FORMAT_RULES` và `extract_stories_info()` trong `pipeline/script_format.py` (sửa cả hai) |
| Đổi giọng đọc | env `TTS_VOICE` (1 giọng, hoặc nhiều giọng cách nhau dấu phẩy để luân phiên mỗi ngày), `TTS_RATE`, `TTS_PITCH`. Mặc định luân phiên Andrew (nam) / Ava (nữ) |
| Chỉnh khung hình, zoom, giới hạn phóng ảnh | `pipeline/config.py` |
| Thêm nơi đăng video | `pipeline/publish.py`, gọi trong `pipeline/main.py` |

## Biến môi trường

| Biến | Ý nghĩa |
|---|---|
| `GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Bắt buộc |
| `UNSPLASH_ACCESS_KEY`, `PIXABAY_API_KEY` | Ảnh stock (thiếu cả hai thì video chỉ còn ảnh bài gốc / nền gradient) |
| `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, `YOUTUBE_REFRESH_TOKEN` | Upload YouTube (thiếu thì bỏ qua, chỉ gửi Telegram để đăng tay) |
| `TOPIC` | Tên file chủ đề trong `topics/`, mặc định `ai_news` |
| `RENDER_ALL_STORIES` | `true` để render tất cả story, mặc định chỉ story đầu |
| `STORY_COUNT` | Số tin Gemini chọn mỗi lần chạy, mặc định `3` (workflow cho chọn 3/4/5) |
| `ARTICLE_URLS` | Link bài cách nhau dấu phẩy: chỉ làm tin từ các bài này (chạy lại tin sau khi sửa bot), bài phải còn trong feed; để trống = tự chọn tin 24h qua |
| `TMP_DIR` | Thư mục file tạm, mặc định `/tmp` (đặt khi chạy thử trên máy không có `/tmp`) |

Cần `ffmpeg` / `ffprobe` trong PATH và các package: `feedparser requests edge-tts pillow`.

## Kiểm tra trước / sau khi sửa code (golden test)

[tests/golden/run_golden.py](tests/golden/run_golden.py) chạy cả pipeline với dữ liệu giả cố định (không gọi mạng, không chạy ffmpeg thật) và ghi lại mọi việc bot định làm: prompt gửi LLM, text gửi TTS, từng lệnh ffmpeg (kèm mã băm ảnh đầu vào), nội dung phụ đề, tin gửi Telegram.

```
pip install feedparser requests edge-tts pillow
python tests/golden/run_golden.py --update   # 1. trước khi sửa: chụp ảnh chuẩn từ code hiện tại
# 2. sửa code
python tests/golden/run_golden.py            # 3. sau khi sửa: GIỐNG HỆT = hành vi không đổi
```

- Dùng khi dọn / tách / refactor code mà không muốn đổi hành vi. Không dùng để chấm video đẹp hay xấu.
- Khi cố ý đổi hành vi (sửa prompt, thông số khung hình...), test sẽ báo KHÁC và chỉ ra chỗ khác đầu tiên; xem đúng ý thì chạy lại `--update`.
- Ảnh chuẩn `tests/golden/expected.json` phụ thuộc máy (font, phiên bản Pillow) nên không commit; luôn chụp và so trên cùng một máy.
