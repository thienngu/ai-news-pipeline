import datetime
import os
import re

from pipeline.publish import schedule_youtube_video, send_telegram_message, youtube_enabled

# Báo giờ đăng trên Telegram theo giờ Việt Nam
VN_TZ = datetime.timezone(datetime.timedelta(hours=7))


def main() -> None:
    """Hẹn giờ đăng các video daily.yml đã upload private (mã video trong caption Telegram), theo thứ tự nhập,
    video đầu sau FIRST_IN_MINUTES phút, các video sau cách nhau GAP_HOURS giờ."""
    if not youtube_enabled():
        raise ValueError("Missing YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET or YOUTUBE_REFRESH_TOKEN environment variable.")
    ids = [v.strip() for v in os.environ.get("VIDEO_IDS", "").split(",") if v.strip()]
    invalid = [v for v in ids if not re.fullmatch(r"[A-Za-z0-9_-]{11}", v)]
    if not ids or invalid:
        raise ValueError(f"VIDEO_IDS must be comma-separated 11-character YouTube video IDs (invalid: {invalid})")
    gap_hours = float(os.environ.get("GAP_HOURS", "").strip() or 3)
    first_in_minutes = float(os.environ.get("FIRST_IN_MINUTES", "").strip() or 10)

    start = datetime.datetime.now(datetime.timezone.utc).replace(second=0, microsecond=0)
    start += datetime.timedelta(minutes=first_in_minutes)
    lines = [f"YouTube schedule: {len(ids)} video(s), {gap_hours:g}h apart"]
    failed = []
    scheduled = 0
    for video_id in ids:
        # Video lỗi không chiếm giờ đăng, video sau dồn lên
        at = start + datetime.timedelta(hours=gap_hours * scheduled)
        # 1 video lỗi (sai mã, đã xóa) thì vẫn hẹn giờ các video còn lại
        try:
            schedule_youtube_video(video_id, at.strftime("%Y-%m-%dT%H:%M:%SZ"))
        except Exception as exc:
            print(f"[WARN] {exc}")
            failed.append(video_id)
            lines.append(f"FAILED · {video_id}")
            continue
        scheduled += 1
        print(f"[INFO] YouTube: {video_id} scheduled for {at:%Y-%m-%d %H:%M} UTC")
        lines.append(f"{at.astimezone(VN_TZ):%d/%m %H:%M} VN · https://youtu.be/{video_id}")
    send_telegram_message("\n".join(lines))
    if failed:
        raise RuntimeError(f"Could not schedule {len(failed)} video(s): {failed}")


if __name__ == "__main__":
    main()
