"""Document -> Markdown conversion (HTML via trafilatura, PDF via PyMuPDF)."""

from __future__ import annotations

import codecs
import re
from collections import Counter
from dataclasses import dataclass

import charset_normalizer
import trafilatura

from .fetcher import FetchError


@dataclass
class Extracted:
    title: str | None
    markdown: str
    language: str | None
    truncated: bool


# ---------------------------------------------------------------------------
# Encoding detection (important for Chinese sites: GB2312/GBK/GB18030, Big5)
# ---------------------------------------------------------------------------

_ENCODING_UPGRADES = {
    # GB2312 and GBK pages routinely contain characters only defined in the
    # superset GB18030, so always decode the family with GB18030.
    "gb2312": "gb18030",
    "gbk": "gb18030",
    "cp936": "gb18030",
    "x-gbk": "gb18030",
    "euc-cn": "gb18030",
    "gb18030": "gb18030",
    "big5": "big5hkscs",
    "cp950": "big5hkscs",
    "shift_jis": "cp932",
    "euc-kr": "cp949",
    "ascii": "utf-8",
    "us-ascii": "utf-8",
}
# Charsets servers often send by default without knowing the real encoding.
_WEAK_CHARSETS = {"iso-8859-1", "latin-1", "latin1", "windows-1252", "cp1252"}

_META_CHARSET_RE = re.compile(
    rb"""<meta[^>]+?charset\s*=\s*["']?\s*([A-Za-z0-9_\-:.]+)""", re.IGNORECASE
)


def _normalize_encoding(name: str | None) -> str | None:
    if not name:
        return None
    try:
        canonical = codecs.lookup(name.strip().lower()).name
    except LookupError:
        return None
    return _ENCODING_UPGRADES.get(canonical, _ENCODING_UPGRADES.get(name.strip().lower(), canonical))


def _decodes_cleanly(data: bytes, encoding: str) -> str | None:
    """Decode, tolerating a few corrupt bytes (real pages are not always clean)."""
    text = data.decode(encoding, errors="replace")
    bad = text.count("�")
    if bad <= max(3, len(text) // 2000):
        return text
    return None


def decode_html(data: bytes, header_charset: str | None = None) -> tuple[str, str]:
    """Return (text, encoding_used)."""
    for bom, enc in ((codecs.BOM_UTF8, "utf-8-sig"), (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16")):
        if data.startswith(bom):
            return data.decode(enc, errors="replace"), enc

    candidates: list[str] = []
    header_enc = _normalize_encoding(header_charset)
    if header_enc and header_charset.strip().lower() not in _WEAK_CHARSETS:
        candidates.append(header_enc)
    meta = _META_CHARSET_RE.search(data[:8192])
    meta_enc = _normalize_encoding(meta.group(1).decode("ascii", "ignore")) if meta else None
    if meta_enc:
        candidates.append(meta_enc)

    # Many Chinese sites moved to UTF-8 but kept a stale <meta charset=gb2312>.
    # Real GBK text is almost never valid UTF-8, so valid UTF-8 wins.
    if any(b > 0x7F for b in data[:65536]) and "utf-8" not in candidates[:1]:
        try:
            return data.decode("utf-8"), "utf-8"
        except UnicodeDecodeError:
            pass

    for enc in candidates:
        text = _decodes_cleanly(data, enc)
        if text is not None:
            return text, enc

    best = charset_normalizer.from_bytes(data[:500_000]).best()
    if best is not None and best.encoding:
        enc = _normalize_encoding(best.encoding) or best.encoding
        return data.decode(enc, errors="replace"), enc

    weak = _normalize_encoding(header_charset)
    enc = weak or "utf-8"
    return data.decode(enc, errors="replace"), enc


# ---------------------------------------------------------------------------
# Language detection
# ---------------------------------------------------------------------------

_MD_NOISE_RE = re.compile(r"\]\([^)]*\)|https?://\S+|[#*_`>|\[\]\-]+")
_HTML_LANG_RE = re.compile(r"<html[^>]*\blang\s*=\s*[\"']?([A-Za-z]{2,3})", re.IGNORECASE)


def detect_language(markdown: str, html: str | None = None) -> str | None:
    sample = _MD_NOISE_RE.sub(" ", markdown[:6000])
    sample = re.sub(r"\s+", " ", sample).strip()
    if len(sample) >= 20:
        try:
            import py3langid

            lang, _score = py3langid.classify(sample)
            return lang
        except Exception:  # pragma: no cover - optional dependency failure
            pass
    if html:
        m = _HTML_LANG_RE.search(html[:4096])
        if m:
            return m.group(1).lower()
    return None


# ---------------------------------------------------------------------------
# Output truncation
# ---------------------------------------------------------------------------


def truncate_markdown(md: str, max_chars: int) -> tuple[str, bool]:
    if len(md) <= max_chars:
        return md, False
    cut = md.rfind("\n\n", 0, max_chars)
    if cut < max_chars * 0.8:
        cut = max_chars
    return md[:cut].rstrip() + "\n", True


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------

_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def _clean_markdown(md: str) -> str:
    md = md.replace("\r\n", "\n")
    md = re.sub(r"[ \t]+\n", "\n", md)
    md = re.sub(r"\n{3,}", "\n\n", md)
    return md.strip() + "\n" if md.strip() else ""


def html_to_markdown(html: str, url: str | None, max_chars: int) -> Extracted:
    options = dict(
        output_format="markdown",
        include_tables=True,
        include_links=True,
        include_formatting=True,
        include_images=False,
        include_comments=False,
        deduplicate=False,
        url=url,
    )
    md = trafilatura.extract(html, **options)
    if not md or len(md) < 200:
        recall = trafilatura.extract(html, favor_recall=True, **options)
        if recall and len(recall) > len(md or ""):
            md = recall
    if not md:
        _tree, text, _length = trafilatura.baseline(html)
        md = text or ""
    md = _clean_markdown(md)
    if not md:
        raise FetchError(422, "no_content", "No readable content could be extracted from the page")

    title = None
    try:
        meta = trafilatura.extract_metadata(html, default_url=url)
        title = meta.title if meta else None
    except Exception:
        title = None
    if not title:
        m = _TITLE_RE.search(html)
        if m:
            title = re.sub(r"\s+", " ", m.group(1)).strip() or None

    # trafilatura usually strips the page's <h1> as "the title"; put it back.
    if title and not md.lstrip().startswith("#") and title not in md[:500]:
        md = f"# {title}\n\n{md}"

    language = detect_language(md, html)
    md, truncated = truncate_markdown(md, max_chars)
    return Extracted(title=title, markdown=md, language=language, truncated=truncated)


def bytes_to_markdown_html(data: bytes, header_charset: str | None, url: str | None, max_chars: int) -> Extracted:
    html, _enc = decode_html(data, header_charset)
    return html_to_markdown(html, url, max_chars)


def text_to_markdown(data: bytes, header_charset: str | None, max_chars: int) -> Extracted:
    text, _enc = decode_html(data, header_charset)
    md = _clean_markdown(text)
    if not md:
        raise FetchError(422, "no_content", "The document is empty")
    title = next((line.lstrip("# ").strip() for line in md.splitlines() if line.strip()), None)
    language = detect_language(md)
    md, truncated = truncate_markdown(md, max_chars)
    return Extracted(title=title[:300] if title else None, markdown=md, language=language, truncated=truncated)


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------

_BULLET_RE = re.compile(r"^\s*[•●▪◦■□◆○·\-–—*]\s+")
_CJK_RE = re.compile(r"[　-〿぀-ヿ㐀-䶿一-鿿豈-﫿＀-￯]")
_PAGE_NUMBER_RE = re.compile(r"^\s*(?:page\s*)?\d{1,4}(?:\s*/\s*\d{1,4})?\s*$", re.IGNORECASE)


def _join_lines(lines: list[str]) -> str:
    out = ""
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if not out:
            out = line
        elif out.endswith("-") and not out.endswith(" -"):
            out = out[:-1] + line  # de-hyphenate
        elif _CJK_RE.match(out[-1]) or _CJK_RE.match(line[0]):
            out += line  # no spaces between CJK characters
        else:
            out += " " + line
    return out


def _rect_overlaps(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return not (a[2] <= b[0] or a[0] >= b[2] or a[3] <= b[1] or a[1] >= b[3])


def pdf_to_markdown(data: bytes, max_pages: int, max_chars: int) -> Extracted:
    import pymupdf

    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception:
        raise FetchError(422, "invalid_pdf", "The PDF could not be parsed") from None
    with doc:
        if doc.needs_pass:
            raise FetchError(422, "encrypted_pdf", "The PDF is password-protected")
        page_count = min(doc.page_count, max_pages)

        # Pass 1: collect text blocks + tables, and font-size statistics.
        size_weights: Counter[float] = Counter()
        pages: list[list[tuple[float, str, float | None, bool]]] = []  # (y, text, size, is_table)
        for pno in range(page_count):
            page = doc[pno]
            items: list[tuple[float, str, float | None, bool]] = []
            table_rects: list[tuple[float, float, float, float]] = []
            try:
                for table in page.find_tables().tables:
                    md_table = table.to_markdown(clean=False).strip()
                    if md_table:
                        rect = tuple(table.bbox)
                        table_rects.append(rect)  # type: ignore[arg-type]
                        items.append((rect[1], md_table, None, True))
            except Exception:
                table_rects = []
                items = []
            info = page.get_text("dict", sort=True)
            for block in info.get("blocks", []):
                if block.get("type") != 0:
                    continue
                bbox = tuple(block["bbox"])
                if any(_rect_overlaps(bbox, r) for r in table_rects):  # type: ignore[arg-type]
                    continue
                lines: list[str] = []
                max_size = 0.0
                for line in block.get("lines", []):
                    direction = line.get("dir", (1.0, 0.0))
                    if abs(direction[1]) > 0.1:  # rotated text: margin stamps, watermarks
                        continue
                    text = "".join(span.get("text", "") for span in line.get("spans", []))
                    for span in line.get("spans", []):
                        t = span.get("text", "").strip()
                        if t:
                            size = round(float(span.get("size", 0)), 1)
                            size_weights[size] += len(t)
                            max_size = max(max_size, size)
                    lines.append(text)
                if not any(line.strip() for line in lines):
                    continue
                # A bulleted block may hold several list items, one per line.
                if any(_BULLET_RE.match(line) for line in lines):
                    text = "\n".join(
                        "- " + _BULLET_RE.sub("", line).strip() if _BULLET_RE.match(line) else line.strip()
                        for line in lines
                        if line.strip()
                    )
                else:
                    text = _join_lines(lines)
                items.append((bbox[1], text, max_size, False))
            items.sort(key=lambda it: it[0])
            pages.append(items)

        body_size = size_weights.most_common(1)[0][0] if size_weights else 0.0

        # Pass 2: render markdown.
        parts: list[str] = []
        headings: list[tuple[int, str]] = []
        for items in pages:
            for _y, text, size, is_table in items:
                if is_table:
                    parts.append(text)
                    continue
                if _PAGE_NUMBER_RE.match(text):
                    continue
                if size and body_size and len(text) <= 200 and "\n" not in text:
                    ratio = size / body_size
                    level = 1 if ratio >= 1.6 else 2 if ratio >= 1.3 else 3 if ratio >= 1.15 else 0
                    if level:
                        parts.append("#" * level + " " + text)
                        headings.append((level, text))
                        continue
                parts.append(text)

        md = _clean_markdown("\n\n".join(parts))
        if page_count < doc.page_count:
            md += f"\n_[Only the first {page_count} of {doc.page_count} pages were converted.]_\n"
        if not md.strip():
            raise FetchError(
                422, "no_text", "The PDF has no extractable text (it may be a scanned image; OCR is not supported)"
            )
        best_heading = min(headings, key=lambda h: h[0])[1] if headings else None  # first top-level one
        title = (doc.metadata or {}).get("title") or best_heading
        language = detect_language(md)
        md, truncated = truncate_markdown(md, max_chars)
        return Extracted(
            title=title.strip() if title else None,
            markdown=md,
            language=language,
            truncated=truncated or page_count < doc.page_count,
        )


def is_pdf(content: bytes, content_type: str) -> bool:
    return content_type in ("application/pdf", "application/x-pdf") or content[:1024].lstrip().startswith(b"%PDF-")


def convert(content: bytes, content_type: str, charset: str | None, url: str, max_chars: int, max_pages: int) -> Extracted:
    if is_pdf(content, content_type):
        return pdf_to_markdown(content, max_pages=max_pages, max_chars=max_chars)
    if content_type in ("text/plain", "text/markdown"):
        return text_to_markdown(content, charset, max_chars)
    return bytes_to_markdown_html(content, charset, url, max_chars)
