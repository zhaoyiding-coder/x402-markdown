from app.extract import bytes_to_markdown_html, decode_html, truncate_markdown

from .conftest import fixture_bytes

MAX = 200_000


def test_english_article_keeps_structure():
    out = bytes_to_markdown_html(fixture_bytes("article_en.html"), "utf-8", "https://blog.example.com/p", MAX)
    md = out.markdown
    assert out.title.startswith("Understanding Payment Protocols")
    assert out.language == "en"
    assert out.truncated is False
    assert "## Why micropayments matter" in md
    assert "### Implementation notes" in md
    assert "- No account or signup is required for the caller." in md
    assert "1. Request the resource." in md or "- Request the resource." in md
    assert "[micropayments](https://example.org/micropayments)" in md
    assert "| Approach | Setup cost | Per-call cost |" in md
    assert "Pay per call over HTTP 402" in md
    # Boilerplate removed
    assert "BUY NOW" not in md
    assert "All rights reserved" not in md


def test_gbk_page_declared_gb2312_decodes_gbk_only_characters():
    data = fixture_bytes("article_gbk.html")
    text, enc = decode_html(data, None)
    assert enc == "gb18030"
    assert "镕" in text and "喆" in text  # not representable in GB2312
    out = bytes_to_markdown_html(data, None, "https://news.example.cn/ai.html", MAX)
    md = out.markdown
    assert out.language == "zh"
    assert out.title.startswith("人工智能助力中文网页内容提取")
    assert "## 编码问题的由来" in md
    assert "“镕”和“喆”字" in md
    assert "- 第一步：识别网页声明的字符集。" in md
    assert "| GBK | 扩展字符集，兼容前者 |" in md
    assert "[编码说明文档](https://example.cn/encoding)" in md
    assert "�" not in md


def test_gbk_charset_from_http_header():
    data = fixture_bytes("article_gbk_nometa.html")
    text, enc = decode_html(data, "GBK")
    assert enc == "gb18030"
    assert "中文网站由于历史原因" in text


def test_gbk_page_without_any_declaration_is_detected():
    data = fixture_bytes("article_gbk_nometa.html")
    text, _enc = decode_html(data, None)
    assert "中文网站由于历史原因" in text
    out = bytes_to_markdown_html(data, None, None, MAX)
    assert out.language == "zh"
    assert "镕" in out.markdown


def test_wrong_latin1_header_does_not_override_meta():
    # Servers often default to ISO-8859-1; the page's own meta must win.
    text, enc = decode_html(fixture_bytes("article_gbk.html"), "ISO-8859-1")
    assert enc == "gb18030"
    assert "中文网页" in text


def test_utf8_page_with_stale_gb2312_meta():
    text, enc = decode_html(fixture_bytes("article_utf8_stale_meta.html"), None)
    assert enc == "utf-8"
    assert "人工智能" in text


def test_output_truncation_flag():
    out = bytes_to_markdown_html(fixture_bytes("article_en.html"), "utf-8", None, 300)
    assert out.truncated is True
    assert len(out.markdown) <= 301


def test_truncate_prefers_paragraph_boundary():
    md = ("a" * 90 + "\n\n") * 10
    cut, truncated = truncate_markdown(md, 500)
    assert truncated
    assert cut.endswith("a\n") and len(cut) <= 500
