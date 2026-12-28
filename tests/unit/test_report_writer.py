import csv
import io
from pathlib import Path

from fulltext_retriever.export.report_writer import (
    csv_report_content,
    follow_up_csv_content,
    write_csv_report,
    write_follow_up_list,
)
from fulltext_retriever.models import (
    AttemptLog,
    DocumentProvenance,
    ReferenceRecord,
    RetrievalResult,
    RetrievalStatus,
)


def test_csv_reports_include_status_attempts_and_quarantine(tmp_path: Path) -> None:
    result = RetrievalResult(
        record=ReferenceRecord(
            source_file="refs.ris",
            doi="10.1000/example",
            title="A study",
            authors=["Ada Author"],
        ),
        status=RetrievalStatus.FAILED_VALIDATION,
        attempts=[
            AttemptLog(
                stage=2,
                provider="unpaywall",
                outcome="failed_validation",
                detail="HTML statt PDF",
            )
        ],
    )

    content = csv_report_content([result])
    row = next(csv.DictReader(io.StringIO(content)))

    assert row["doi"] == "10.1000/example"
    assert row["status"] == "failed_validation"
    assert row["quarantine_status"] == "review_required"
    assert "HTML statt PDF" in row["attempts"]

    report_path = write_csv_report([result], tmp_path / "reports" / "report.csv")
    assert report_path.read_text(encoding="utf-8") == content


def test_csv_report_includes_provenance_and_review_warnings() -> None:
    result = RetrievalResult(
        record=ReferenceRecord(source_file="refs.ris", doi="10.1000/example"),
        status=RetrievalStatus.FOUND_PDF,
        sha256="digest",
        provenance=DocumentProvenance(
            source_host="example.org",
            license_hint="cc-by",
            page_count=1,
            review_reasons=["Vollständigkeit prüfen"],
        ),
    )
    row = next(csv.DictReader(io.StringIO(csv_report_content([result]))))
    assert row["sha256"] == "digest"
    assert row["source_host"] == "example.org"
    assert row["license_hint"] == "cc-by"
    assert row["page_count"] == "1"
    assert row["review_reasons"] == "Vollständigkeit prüfen"
    follow_up = next(csv.DictReader(io.StringIO(follow_up_csv_content([result]))))
    assert follow_up["status"] == "found_pdf"
    assert follow_up["reason"] == "Vollständigkeit prüfen"
    assert "manuell prüfen" in follow_up["next_action"]


def test_follow_up_csv_contains_only_unresolved_records(tmp_path: Path) -> None:
    found = RetrievalResult(
        record=ReferenceRecord(source_file="refs.csv", doi="10.1000/found"),
        status=RetrievalStatus.FOUND_PDF,
    )
    missing = RetrievalResult(
        record=ReferenceRecord(
            source_file="refs.csv",
            doi="10.1000/missing",
            authors=["Ada Author", "Grace Author"],
        ),
        status=RetrievalStatus.NOT_FOUND,
    )

    content = follow_up_csv_content([found, missing])
    rows = list(csv.DictReader(io.StringIO(content)))

    assert len(rows) == 1
    assert rows[0]["doi"] == "10.1000/missing"
    assert rows[0]["authors"] == "Ada Author; Grace Author"
    assert "manuell anfragen" in rows[0]["next_action"]
    assert "Hochschulbibliothek" in rows[0]["next_action"]
    assert "Open Access Button" not in content
    assert write_follow_up_list([found, missing], tmp_path / "follow_up.csv").is_file()


def test_follow_up_for_record_without_doi_requests_metadata_completion() -> None:
    missing_doi = RetrievalResult(
        record=ReferenceRecord(
            source_file="refs.ris",
            title="A study without DOI",
        ),
        status=RetrievalStatus.NOT_FOUND,
        attempts=[
            AttemptLog(
                stage=1,
                provider="input_validation",
                outcome="skipped",
                detail="Kein DOI; nicht erneut abgefragt.",
            )
        ],
    )

    row = next(csv.DictReader(io.StringIO(follow_up_csv_content([missing_doi]))))

    assert row["doi"] == ""
    assert row["reason"] == "Kein DOI; nicht erneut abgefragt."
    assert "DOI" in row["next_action"]
