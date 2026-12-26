from pathlib import Path

import pytest

from fulltext_retriever.validation.pdf_validator import validate_pdf_file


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
