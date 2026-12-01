import html
from html.parser import HTMLParser
import re
from urllib.parse import urljoin, urlparse

from PIL import Image
import requests

from pipeline.config import TMP_DIR
from pipeline.images.filters import _is_low_detail_or_blank, _is_suspect_image_url
from pipeline.layout import _displayed_region
from pipeline.utils import _make_run_id, _safe_remove
from topics import topic


ARTICLE_IMG_SKIP_RE = re.compile(
    r"(?<![a-z])(?:avatars?|authors?|profile|logos?|icons?|favicon|emoji|sprite|badge|headshot|placeholder)(?![a-z])"
)


# Lưới an toàn: loại ảnh có tên file / alt / chú thích ghi nguồn agency
AGENCY_CREDIT_RE = re.compile(
    r"getty|shutterstock|istock|reuters|alamy|corbis|bloomberg|associated press|\bap photo|\bafp\b|\bepa\b",
    flags=re.IGNORECASE,
)

# Ảnh bài gốc lớn hơn mức này thì bỏ (tránh tải file khổng lồ)
MAX_ARTICLE_IMAGE_BYTES = 15 * 1024 * 1024


def _is_first_party_url(url: str) -> bool:
    """https + host thuộc ARTICLE_IMAGE_DOMAINS: chặn URL do bài viết nhúng trỏ sang host lạ/nội bộ (SSRF)."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and any(host == d or host.endswith(f".{d}") for d in topic.ARTICLE_IMAGE_DOMAINS)


def _largest_srcset(srcset: str) -> str:
    best_url, best_size = "", -1.0
    for cand in re.split(r",\s+", srcset.strip()):
        bits = cand.split()
        if not bits:
            continue
        try:
            size = float(bits[1][:-1]) if len(bits) > 1 else 1.0
        except ValueError:
            size = 0.0
        if size > best_size:
            best_url, best_size = bits[0], size
    return best_url


# Class CSS của khung thân bài (TechCrunch, The Verge, Hugging Face...) và của vùng cần bỏ qua; dùng chung cho lấy ảnh và lấy chữ
ARTICLE_CONTENT_HINTS = (
    "entry-content", "entry-body", "post-content", "article-body",
    "article-content", "blog-content", "story-body",
)
ARTICLE_SKIP_HINTS = (
    "recirc", "related", "author", "byline", "sidebar", "rail",
    "footer", "newsletter", "comment", "promo", "advert",
)
HTML_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}


class _ArticleImageParser(HTMLParser):
    """Gom ảnh trong phần thân bài viết, bỏ ảnh tác giả / bài liên quan / quảng cáo."""

    CONTENT_HINTS = ARTICLE_CONTENT_HINTS
    SKIP_HINTS = ARTICLE_SKIP_HINTS
    VOID_TAGS = HTML_VOID_TAGS

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[tuple[str, str, str]] = []
        self._found: list[tuple[str, str, int]] = []
        self._figure_stack: list[int] = []
        self._figure_count = 0
        self._captions: dict[int, str] = {}

    @property
    def images(self) -> list[tuple[str, str]]:
        """(src, credit text = alt + chú thích của <figure> chứa ảnh)."""
        return [(src, f"{alt} {self._captions.get(fig, '')}".strip()) for src, alt, fig in self._found]

    def handle_starttag(self, tag, attrs):
        attr = {k: (v or "") for k, v in attrs}
        if tag == "figure":
            self._figure_count += 1
            self._figure_stack.append(self._figure_count)
        if tag == "img":
            self._collect(attr)
        elif tag not in self.VOID_TAGS:
            self.stack.append((tag, attr.get("class", "").lower(), attr.get("href", "")))

    def handle_endtag(self, tag):
        if tag == "figure" and self._figure_stack:
            self._figure_stack.pop()
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if self._figure_stack and any(tag == "figcaption" for tag, _cls, _href in self.stack):
            fig = self._figure_stack[-1]
            self._captions[fig] = f"{self._captions.get(fig, '')} {data}"

    def _collect(self, attr: dict[str, str]) -> None:
        classes = " ".join(cls for _tag, cls, _href in self.stack)
        if not any(h in classes for h in self.CONTENT_HINTS) or any(h in classes for h in self.SKIP_HINTS):
            return
        # <aside> trong thân bài thường là khung tác giả / bài đọc thêm
        if any(tag == "aside" for tag, _cls, _href in self.stack):
            return
        link = next((href for tag, _cls, href in reversed(self.stack) if tag == "a" and href), "")
        # Ảnh bọc link sang trang khác thường là thumbnail bài liên quan
        if link and not re.search(r"\.(?:jpe?g|png|webp)(?:\?|$)", link, flags=re.IGNORECASE):
            return
        src = (
            _largest_srcset(attr.get("srcset") or attr.get("data-srcset") or "")
            or attr.get("data-src")
            or attr.get("data-lazy-src")
            or attr.get("src")
            or ""
        )
        if src and not src.startswith("data:"):
            fig = self._figure_stack[-1] if self._figure_stack else 0
            self._found.append((src.strip(), f"{attr.get('alt', '')} {attr.get('title', '')}", fig))


def fetch_article_images(article_url: str, max_images: int = 2, story_context: str = "") -> list[str]:
    """Lấy toàn bộ ảnh của bài báo gốc (ảnh đại diện + ảnh trong thân bài), loại ảnh tác giả/logo/bài liên quan."""
    if not article_url or not article_url.startswith("http"):
        return []
    if not _is_first_party_url(article_url):
        print(f"[INFO] Skip article images from {urlparse(article_url).netloc.lower()}: not a first-party image source")
        return []
    headers = {"User-Agent": "Mozilla/5.0 (compatible; TechNewsBot/1.0)"}
    try:
        resp = requests.get(article_url, headers=headers, timeout=12)
        resp.raise_for_status()
        page_html = resp.text
    except Exception as exc:
        print(f"[WARN] Fetch article HTML failed ({article_url}): {exc}")
        return []

    meta_patterns = [
        r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
        r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']twitter:image["\']',
    ]
    raw_candidates: list[tuple[str, str]] = []
    for pat in meta_patterns:
        raw_candidates.extend((m, "") for m in re.findall(pat, page_html, flags=re.IGNORECASE))
    parser = _ArticleImageParser()
    try:
        parser.feed(page_html)
    except Exception as exc:
        print(f"[WARN] Parse article HTML failed ({article_url}): {exc}")
    raw_candidates.extend(parser.images)

    candidates: list[str] = []
    for raw, credit in raw_candidates:
        abs_url = urljoin(article_url, html.unescape(raw).strip())
        if AGENCY_CREDIT_RE.search(f"{abs_url} {credit}"):
            continue
        # WordPress (TechCrunch, The Verge): bỏ tham số resize/crop để lấy ảnh gốc độ phân giải cao
        if "/wp-content/uploads/" in abs_url:
            abs_url = abs_url.split("?", 1)[0]
        low = abs_url.lower()
        if (
            _is_first_party_url(abs_url)
            and abs_url not in candidates
            and not low.split("?", 1)[0].endswith(".svg")
            and not ARTICLE_IMG_SKIP_RE.search(low)
            and not _is_suspect_image_url(abs_url, story_context=story_context)
        ):
            candidates.append(abs_url)

    run_id = _make_run_id()
    saved_paths: list[str] = []
    for idx, img_url in enumerate(candidates, start=1):
        if len(saved_paths) >= max_images:
            break
        raw_path = f"{TMP_DIR}/article_raw_{run_id}_{idx}"
        final_path = f"{TMP_DIR}/article_img_{run_id}_{idx}.jpg"
        try:
            with requests.get(img_url, headers=headers, timeout=15, stream=True) as r:
                r.raise_for_status()
                size = 0
                with open(raw_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=65536):
                        size += len(chunk)
                        if size > MAX_ARTICLE_IMAGE_BYTES:
                            raise ValueError(f"image larger than {MAX_ARTICLE_IMAGE_BYTES} bytes")
                        f.write(chunk)
            with Image.open(raw_path) as im:
                im = im.convert("RGB")
                w, h = im.size
                if w < 640 or h < 360:
                    _safe_remove(final_path)
                    continue
                ratio = max(w / h, h / w)
                if ratio > 2.4:
                    _safe_remove(final_path)
                    continue
                im.thumbnail((2600, 2600))
                if _is_low_detail_or_blank(_displayed_region(im)):
                    continue
                im.save(final_path, "JPEG", quality=90)
                saved_paths.append(final_path)
        except Exception as exc:
            print(f"[WARN] Download article image failed ({img_url}): {exc}")
            _safe_remove(final_path)
        finally:
            _safe_remove(raw_path)

    return saved_paths
