from html.parser import HTMLParser

import requests

from pipeline.images.article import ARTICLE_CONTENT_HINTS, ARTICLE_SKIP_HINTS, HTML_VOID_TAGS

# Đủ để LLM nắm sự việc chính (phần đầu bài), không làm prompt quá dài khi gửi ~12 bài
MAX_ARTICLE_TEXT_CHARS = 2500


class _ArticleTextParser(HTMLParser):
    """Gom chữ các đoạn văn của thân bài; bỏ khung tác giả, bài liên quan, quảng cáo, chú thích ảnh."""

    # Không lấy <li>: trên trang báo đa số là menu, tag, nút follow/chia sẻ
    TEXT_TAGS = {"p", "h2", "h3", "blockquote"}
    SKIP_TAGS = {"aside", "figure", "nav", "footer", "header", "form", "script", "style", "noscript"}

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[tuple[str, str]] = []
        self.blocks: list[tuple[bool, bool, str]] = []  # (trong khung thân bài, trong <article>, chữ)
        self._buf: list[str] | None = None
        self._buf_depth = 0
        self._buf_where = (False, False)

    def handle_starttag(self, tag, attrs):
        if tag in HTML_VOID_TAGS:
            return
        self.stack.append((tag, (dict(attrs).get("class") or "").lower()))
        if tag in self.TEXT_TAGS and self._buf is None:
            classes = " ".join(cls for _tag, cls in self.stack)
            if any(h in classes for h in ARTICLE_SKIP_HINTS) or any(t in self.SKIP_TAGS for t, _cls in self.stack):
                return
            self._buf = []
            self._buf_depth = len(self.stack)
            self._buf_where = (
                any(h in classes for h in ARTICLE_CONTENT_HINTS),
                any(t == "article" for t, _cls in self.stack),
            )

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break
        if self._buf is not None and len(self.stack) < self._buf_depth:
            text = " ".join("".join(self._buf).split())
            self.blocks.append((*self._buf_where, text))
            self._buf = None

    def handle_data(self, data):
        if self._buf is not None:
            self._buf.append(data)

    def paragraphs(self) -> list[str]:
        """Ưu tiên đoạn trong khung thân bài, không có thì trong <article>; bỏ dòng ngắn kiểu nút bấm/menu."""
        for pick in (lambda b: b[0], lambda b: b[1]):
            found = [text for *where, text in self.blocks if pick(where) and len(text) >= 40]
            if found:
                return found
        return []


def fetch_article_text(article_url: str, max_chars: int = MAX_ARTICLE_TEXT_CHARS) -> str:
    """Chữ phần thân bài (cắt ở max_chars) để LLM viết đúng nội dung bài, không chỉ dựa vào tóm tắt RSS."""
    headers = {"User-Agent": "Mozilla/5.0 (compatible; TechNewsBot/1.0)"}
    try:
        resp = requests.get(article_url, headers=headers, timeout=12)
        resp.raise_for_status()
    except Exception as exc:
        print(f"[WARN] Fetch article text failed ({article_url}): {exc}")
        return ""
    parser = _ArticleTextParser()
    try:
        parser.feed(resp.text)
    except Exception as exc:
        print(f"[WARN] Parse article text failed ({article_url}): {exc}")
    text = "\n".join(parser.paragraphs())
    if len(text) > max_chars:
        text = text[:max_chars].rsplit(" ", 1)[0] + " ..."
    return text
