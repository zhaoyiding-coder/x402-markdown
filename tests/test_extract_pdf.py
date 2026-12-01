import pytest

from app.extract import convert, is_pdf, pdf_to_markdown
from app.fetcher import FetchError

from .conftest import make_pdf


def test_pdf_to_markdown_structure():
    out = pdf_to_markdown(make_pdf(), max_pages=50, max_chars=200_000)
    md = out.markdown
    assert out.title == "Quarterly Report"
    assert md.startswith("# Quarterly Report")
    assert "## Overview" in md or "### Overview" in md
    # wrapped body lines are joined into one paragraph
    assert "new customers in several regions" in md
    assert "- First highlight of the quarter" in md
    assert "中文段落：本季度收入稳步增长。" in md
    assert "|Region|Revenue|" in md and "|North|120|" in md
    assert out.truncated is False
    # the lone page number is dropped
    assert "\n1\n" not in md


def test_pdf_detected_by_magic_bytes():
    data = make_pdf()
    assert is_pdf(data, "application/octet-stream")
    out = convert(data, "application/octet-stream", None, "https://x.example/file", 200_000, 50)
    assert "Quarterly Report" in out.markdown


def test_pdf_page_limit_sets_truncated():
    out = pdf_to_markdown(make_pdf(pages=3), max_pages=2, max_chars=200_000)
    assert out.truncated is True
    assert "Quarterly Report 2" in out.markdown
    assert "Quarterly Report 3" not in out.markdown
    assert "first 2 of 3 pages" in out.markdown


def test_encrypted_pdf_is_refused():
    with pytest.raises(FetchError) as exc:
        pdf_to_markdown(make_pdf(encrypted=True), max_pages=50, max_chars=200_000)
    assert exc.value.status_code == 422
    assert exc.value.code == "encrypted_pdf"


def test_garbage_pdf_is_refused():
    with pytest.raises(FetchError) as exc:
        pdf_to_markdown(b"%PDF-1.7 this is not really a pdf", max_pages=50, max_chars=200_000)
    assert exc.value.status_code == 422
