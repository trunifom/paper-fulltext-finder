from pathlib import Path

import pikepdf
import pytest

from fulltext_retriever.validation.pdf_validator import pdf_title_review_reason, validate_pdf_file


def test_rejects_html_false_200(tmp_path: Path) -> None:
    fake_pdf = tmp_path / "challenge.pdf"
    fake_pdf.write_bytes(b"<!DOCTYPE html><html><body>Access denied</body></html>" + b" " * 3000)
    result = validate_pdf_file(fake_pdf, min_bytes=100, use_pikepdf=False)
    assert not result.valid
    assert "False-200" in result.reason


def test_accepts_pdf_magic_header_without_pikepdf(tmp_path: Path) -> None:
    dummy_pdf = tmp_path / "sample.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.7\n" + b"0" * 3000)
    result = validate_pdf_file(dummy_pdf, min_bytes=100, use_pikepdf=False)
    assert result.valid


def test_reads_only_pdf_header_without_loading_full_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    large_pdf = tmp_path / "large.pdf"
    large_pdf.write_bytes(b"%PDF-1.7\n" + b"0" * 2_000_000)

    def fail_if_read_bytes_is_used(_path: Path) -> bytes:
        raise AssertionError("The complete PDF must not be read into memory.")

    monkeypatch.setattr(Path, "read_bytes", fail_if_read_bytes_is_used)

    result = validate_pdf_file(large_pdf, min_bytes=100, use_pikepdf=False)

    assert result.valid


@pytest.mark.parametrize(
    ("metadata_title", "expected_title", "expected_reason"),
    [
        ("Eine Studie: Test!", "eine studie test", None),
        ("Andere Studie", "Eine Studie", "weichen"),
        (None, "Eine Studie", "fehlen"),
        ("Eine Studie", " -- ", None),
    ],
)
def test_pdf_title_review_uses_metadata_conservatively(
    tmp_path: Path, metadata_title: str | None, expected_title: str, expected_reason: str | None
) -> None:
    path = tmp_path / "study.pdf"
    pdf = pikepdf.Pdf.new()
    pdf.add_blank_page()
    if metadata_title is not None:
        pdf.docinfo["/Title"] = pikepdf.String(metadata_title)
    pdf.save(path)

    reason = pdf_title_review_reason(path, expected_title, use_pikepdf=True)
    if expected_reason is None:
        assert reason is None
    else:
        assert reason is not None and expected_reason in reason


def test_pdf_title_review_reports_unavailable_checks(tmp_path: Path) -> None:
    path = tmp_path / "invalid.pdf"
    path.write_bytes(b"not a pdf")
    assert "nicht geprüft" in (pdf_title_review_reason(path, "Title", False) or "")
    assert "nicht gelesen" in (pdf_title_review_reason(path, "Title", True) or "")


def test_pdf_title_review_reports_password_protected_document(tmp_path: Path) -> None:
    path = tmp_path / "protected.pdf"
    pdf = pikepdf.Pdf.new()
    pdf.add_blank_page()
    pdf.save(path, encryption=pikepdf.Encryption(owner="owner", user="password"))

    reason = pdf_title_review_reason(path, "Title", use_pikepdf=True)

    assert reason is not None and "nicht gelesen" in reason
